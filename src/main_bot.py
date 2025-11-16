import argparse
import logging
import os
import sys
import time
import json
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Set

import tweepy
from dotenv import load_dotenv

# Lazy imports for heavy libs (only used when needed)
try:
	import matplotlib  # type: ignore
	matplotlib.use("Agg")  # headless backend for servers/CI
	import matplotlib.pyplot as plt  # type: ignore
	import numpy as np  # type: ignore
except Exception:  # pragma: no cover
	plt = None  # type: ignore
	np = None  # type: ignore


def load_environment() -> None:
	"""
	Load environment variables from a .env file if present.
	"""
	load_dotenv(override=False)


def get_env_var(name: str, required: bool = True) -> Optional[str]:
	value = os.getenv(name)
	if required and not value:
		raise RuntimeError(f"Missing required environment variable: {name}")
	return value


def build_x_client() -> tweepy.Client:
	"""
	Builds and returns a tweepy Client for X (Twitter) API v2.
	For write operations, both user context tokens and app keys are needed.
	"""
	bearer_token = get_env_var("X_BEARER_TOKEN")
	api_key = get_env_var("X_API_KEY")
	api_secret = get_env_var("X_API_SECRET")
	access_token = get_env_var("X_ACCESS_TOKEN")
	access_token_secret = get_env_var("X_ACCESS_TOKEN_SECRET")

	client = tweepy.Client(
		bearer_token=bearer_token,
		consumer_key=api_key,
		consumer_secret=api_secret,
		access_token=access_token,
		access_token_secret=access_token_secret,
		wait_on_rate_limit=True,
	)
	return client


def post_tweet(client: tweepy.Client, text: str) -> str:
	response = client.create_tweet(text=text)
	tweet_id = str(response.data.get("id"))
	logging.info("Tweet posted: %s", tweet_id)
	return tweet_id


def reply_to_tweet(client: tweepy.Client, text: str, in_reply_to_tweet_id: str) -> str:
	response = client.create_tweet(text=text, in_reply_to_tweet_id=in_reply_to_tweet_id)
	reply_id = str(response.data.get("id"))
	logging.info("Replied with tweet: %s", reply_id)
	return reply_id


def search_recent_tweets(
	client: tweepy.Client, query: str, max_results: int = 10
) -> List[tweepy.Tweet]:
	"""
	Search recent tweets using a v2 recent search query.
	Example query: "python lang:en -is:retweet"
	"""
	max_results = max(10, min(max_results, 100))
	response = client.search_recent_tweets(
		query=query,
		max_results=max_results,
		tweet_fields=["author_id", "created_at", "public_metrics", "in_reply_to_user_id"],
		expansions=["author_id"],
		user_fields=["username"],
	)
	return list(response.data or [])


def build_x_api_v1() -> tweepy.API:
	"""
	Build Tweepy API v1.1 client for media upload and some actions.
	"""
	api_key = get_env_var("X_API_KEY")
	api_secret = get_env_var("X_API_SECRET")
	access_token = get_env_var("X_ACCESS_TOKEN")
	access_token_secret = get_env_var("X_ACCESS_TOKEN_SECRET")
	auth = tweepy.OAuth1UserHandler(api_key, api_secret, access_token, access_token_secret)
	return tweepy.API(auth, wait_on_rate_limit=True)


def upload_image_and_get_media_id(api_v1: tweepy.API, image_path: str) -> str:
	upload = api_v1.media_upload(image_path)
	return str(upload.media_id)


class KeywordStream(tweepy.StreamingClient):
	def __init__(self, bearer_token: str, client_for_actions: tweepy.Client):
		super().__init__(bearer_token=bearer_token, wait_on_rate_limit=True)
		self.client_for_actions = client_for_actions

	def on_tweet(self, tweet: tweepy.Tweet) -> None:
		# Ignore own tweets (if possible)
		owner_username = os.getenv("BOT_OWNER_USERNAME")
		if owner_username and hasattr(tweet, "author_id"):
			# We do not have author username directly here without expansions,
			# so keep this as a placeholder for now or filter in the rule.
			pass

		logging.info("Matched Tweet %s: %s", tweet.id, getattr(tweet, "text", ""))
		# Example: do nothing by default. You could reply, like, etc. here.
		# self.client_for_actions.like(tweet.id)

	def on_connection_error(self):
		logging.error("Stream connection error")
		self.disconnect()

	def on_exception(self, exception):
		logging.exception("Stream exception: %s", exception)
		self.disconnect()


def ensure_stream_rule(stream: KeywordStream, rule_value: str) -> None:
	existing = stream.get_rules()
	ids_to_delete: List[str] = []
	for r in (existing.data or []):
		# Keep only exact same rule, delete others to simplify
		if r.value != rule_value:
			ids_to_delete.append(r.id)
	if ids_to_delete:
		stream.delete_rules(ids_to_delete)
	if not (existing.data and any(r.value == rule_value for r in existing.data)):
		stream.add_rules(tweepy.StreamRule(value=rule_value))


def run_stream(bearer_token: str, client: tweepy.Client, rule_value: str) -> None:
	stream = KeywordStream(bearer_token=bearer_token, client_for_actions=client)
	ensure_stream_rule(stream, rule_value)
	logging.info("Starting filtered stream with rule: %s", rule_value)
	stream.filter(expansions=["author_id"], tweet_fields=["author_id", "created_at", "public_metrics"])


def extract_tweet_id(raw: str) -> str:
	"""
	Accepts a tweet URL or a raw tweet id and returns the id.
	"""
	raw = raw.strip()
	if raw.isdigit():
		return raw
	# URL formats: https://x.com/user/status/1234567890123456789
	parts = raw.split("/status/")
	if len(parts) == 2:
		return parts[1].split("?")[0]
	raise ValueError("Could not extract tweet id from input")


def fetch_tweet_text(client: tweepy.Client, tweet_id: str) -> Optional[str]:
	try:
		resp = client.get_tweet(id=tweet_id, tweet_fields=["text"])
		if resp and getattr(resp, "data", None):
			return getattr(resp.data, "text", None)
	except Exception:
		pass
	return None


def fetch_replies_for_tweet(
	client: tweepy.Client,
	tweet_id: str,
	max_replies: int = 500,
	lang_filter: Optional[str] = None,
) -> List[str]:
	"""
	Fetch replies to a given tweet id using conversation_id search.
	"""
	query = f"conversation_id:{tweet_id} -is:retweet -is:quote"
	tweet_fields = ["lang", "created_at"]
	replies: List[str] = []

	paginator = tweepy.Paginator(
		client.search_recent_tweets,
		query=query,
		max_results=100,
		tweet_fields=tweet_fields,
	)
	for page in paginator:
		if not page.data:
			continue
		for t in page.data:
			text = getattr(t, "text", "") or ""
			if not text:
				continue
			if lang_filter:
				if getattr(t, "lang", None) != lang_filter:
					continue
			replies.append(text)
			if len(replies) >= max_replies:
				return replies
	return replies


class SentimentAnalyzer:
	def __init__(self, language: str = "tr"):
		self.language = language
		# Minimal Turkish lexicon fallback. For production, plug a transformer model.
		self.positive_words = {
			# Stance-oriented (no emotional words)
			"katılıyorum", "doğru", "adil", "haklı", "onaylıyorum",
			"destekliyorum", "destek", "kabul", "mantıklı", "uygun",
			"evet", "doğru buluyorum",
		}
		self.negative_words = {
			# Stance-oriented (no emotional words)
			"katılmıyorum", "yanlış", "haksız", "adaletsiz", "onaylamıyorum",
			"karşıyım", "itiraz", "mantıksız", "reddediyorum", "uygunsuz",
			"hayır", "yanlış buluyorum",
		}

	def classify(self, text: str) -> str:
		"""
		Return one of: 'positive', 'negative', 'neutral'.
		Very simple heuristic: token presence in small lexicon with tie=neutral.
		"""
		low = (text or "").lower()
		pos_hits = sum(1 for w in self.positive_words if w in low)
		neg_hits = sum(1 for w in self.negative_words if w in low)
		if pos_hits > neg_hits:
			return "positive"
		if neg_hits > pos_hits:
			return "negative"
		return "neutral"

	def analyze_many(self, texts: List[str]) -> List[str]:
		return [self.classify(t) for t in texts]


class TransformerSentimentAnalyzer(SentimentAnalyzer):
	def __init__(self, language: str = "tr", model_name: Optional[str] = None):
		super().__init__(language=language)
		self.pipeline = None
		self.model_name = model_name or os.getenv("TRANSFORMER_MODEL") or "savasy/bert-base-turkish-sentiment-cased"
		try:
			from transformers import pipeline  # type: ignore

			self.pipeline = pipeline(
				task="sentiment-analysis",
				model=self.model_name,
				trust_remote_code=True,
			)
		except Exception as e:  # pragma: no cover
			logging.warning("Transformer sentiment disabled (%s); falling back to lexicon.", e)
			self.pipeline = None

	def _map_label(self, raw: str) -> str:
		l = (raw or "").lower()
		if l.startswith("pos"):
			return "positive"
		if l.startswith("neg"):
			return "negative"
		if l.startswith("neu"):
			return "neutral"
		# some models use numeric labels
		if l in {"label_2", "2"}:
			return "positive"
		if l in {"label_0", "0"}:
			return "negative"
		if l in {"label_1", "1"}:
			return "neutral"
		return "neutral"

	def analyze_many(self, texts: List[str]) -> List[str]:
		if self.pipeline is None:
			return super().analyze_many(texts)
		if not texts:
			return []
		results = self.pipeline(texts, truncation=True)
		labels: List[str] = []
		for r in results:
			lbl = r.get("label") if isinstance(r, dict) else None
			labels.append(self._map_label(str(lbl or "")))
		return labels


def build_sentiment_analyzer(language: str) -> SentimentAnalyzer:
	if (os.getenv("USE_TRANSFORMER") or "false").lower() in {"1", "true", "yes"}:
		return TransformerSentimentAnalyzer(language=language)
	return SentimentAnalyzer(language=language)


def aggregate_sentiments(labels: List[str]) -> Dict[str, int]:
	counts: Dict[str, int] = {"positive": 0, "negative": 0, "neutral": 0}
	for lbl in labels:
		if lbl in counts:
			counts[lbl] += 1
		else:
			counts["neutral"] += 1
	return counts


def compute_percentages(counts: Dict[str, int]) -> Dict[str, float]:
	total = max(1, sum(counts.values()))
	return {k: (v * 100.0) / total for k, v in counts.items()}


def get_side_labels() -> Tuple[str, str, str]:
	preset = (os.getenv("SIDE_LABELS_SET") or "GENERIC").upper()
	if preset == "EVET_HAYIR":
		return "Evet", "Hayır", "Nötr"
	if preset == "DOGRU_YANLIS":
		return "Doğru Buluyor", "Yanlış Buluyor", "Nötr"
	if preset == "DESTEK_KARSI":
		return "Destekliyor", "Karşı Çıkıyor", "Nötr"
	# Custom or generic fallback
	pos = os.getenv("SIDE_LABEL_POSITIVE") or "Katılıyor"
	neg = os.getenv("SIDE_LABEL_NEGATIVE") or "Katılmıyor"
	neu = os.getenv("SIDE_LABEL_NEUTRAL") or "Nötr"
	return pos, neg, neu


def _labels_for_preset(preset: str) -> Tuple[str, str, str]:
	p = preset.upper().strip()
	if p == "EVET_HAYIR":
		return "Evet", "Hayır", "Nötr"
	if p == "DOGRU_YANLIS":
		return "Doğru Buluyor", "Yanlış Buluyor", "Nötr"
	if p == "DESTEK_KARSI":
		return "Destekliyor", "Karşı Çıkıyor", "Nötr"
	return get_side_labels()


def _parse_label_rules_from_env() -> List[Tuple[re.Pattern, str]]:
	rules_str = os.getenv("SIDE_LABEL_RULES") or ""
	rules: List[Tuple[re.Pattern, str]] = []
	for part in rules_str.split(";"):
		part = part.strip()
		if not part:
			continue
		if ":" not in part:
			continue
		pat, preset = part.split(":", 1)
		try:
			rules.append((re.compile(pat.strip(), re.IGNORECASE), preset.strip()))
		except re.error:
			continue
	return rules


def select_labels_by_text(text: str) -> Optional[Tuple[str, str, str]]:
	rules = _parse_label_rules_from_env()
	for pattern, preset in rules:
		if pattern.search(text or ""):
			return _labels_for_preset(preset)
	return None


def render_pie_chart(output_path: str, counts: Dict[str, int], topic: str, labels_override: Optional[Tuple[str, str, str]] = None) -> None:
	if plt is None or np is None:
		raise RuntimeError("matplotlib/numpy are required for charting. Please install requirements.")

	if labels_override is None:
		pos_label, neg_label, neu_label = get_side_labels()
	else:
		pos_label, neg_label, neu_label = labels_override
	labels = [pos_label, neg_label, neu_label]
	sizes = [counts.get("positive", 0), counts.get("negative", 0), counts.get("neutral", 0)]
	colors = ["#24a148", "#da1e28", "#8d8d8d"]

	fig, ax = plt.subplots(figsize=(6, 6), dpi=200)
	wedges, texts, autotexts = ax.pie(
		sizes,
		labels=labels,
		colors=colors,
		autopct="%1.0f%%",
		startangle=140,
		textprops={"color": "white", "weight": "bold"},
	)
	ax.set_title(f"📊 Kamuoyu Ne Diyor?\n{topic}", fontsize=12, weight="bold")
	ax.axis("equal")

	os.makedirs(os.path.dirname(output_path), exist_ok=True)
	plt.savefig(output_path, bbox_inches="tight", facecolor="#1a1a1a")
	plt.close(fig)


def format_result_tweet(topic: str, total: int, percentages: Dict[str, float], labels_override: Optional[Tuple[str, str, str]] = None) -> str:
	pos = round(percentages.get("positive", 0))
	neg = round(percentages.get("negative", 0))
	neu = round(percentages.get("neutral", 0))
	if labels_override is None:
		pos_label, neg_label, neu_label = get_side_labels()
	else:
		pos_label, neg_label, neu_label = labels_override
	return (
		f"📊 KAMUOYU NE DIYOR?\n"
		f"[KONU]: {topic}\n\n"
		f"Analiz edilen {total} yoruma göre:\n"
		f"%{pos} {pos_label} • %{neg} {neg_label} • %{neu} {neu_label}"
	)


def find_candidate_tweets(
	client: tweepy.Client,
	query: str,
	min_likes: int,
	min_replies: int,
	max_results: int = 50,
) -> List[Tuple[str, int, int, str]]:
	"""
	Returns list of (tweet_id, like_count, reply_count, text) that meet thresholds.
	"""
	resp = client.search_recent_tweets(
		query=query,
		max_results=min(100, max_results),
		tweet_fields=["public_metrics"],
	)
	results: List[Tuple[str, int, int, str]] = []
	for t in (resp.data or []):
		metrics = getattr(t, "public_metrics", {}) or {}
		like_count = int(metrics.get("like_count", 0))
		reply_count = int(metrics.get("reply_count", 0))
		if like_count >= min_likes and reply_count >= min_replies:
			results.append((str(t.id), like_count, reply_count, getattr(t, "text", "")))
	return sorted(results, key=lambda x: (x[1] + x[2]), reverse=True)


def _state_paths() -> Tuple[Path, Path]:
	state_dir = Path("data")
	processed_file = state_dir / "processed.json"
	return state_dir, processed_file


def _load_processed_ids() -> Set[str]:
	_, processed_file = _state_paths()
	if processed_file.exists():
		try:
			with processed_file.open("r", encoding="utf-8") as f:
				data = json.load(f)
				if isinstance(data, list):
					return set(str(x) for x in data)
		except Exception:
			logging.warning("Failed to read processed.json, starting fresh")
	return set()


def _save_processed_ids(ids: Set[str]) -> None:
	state_dir, processed_file = _state_paths()
	state_dir.mkdir(parents=True, exist_ok=True)
	with processed_file.open("w", encoding="utf-8") as f:
		json.dump(sorted(list(ids)), f, ensure_ascii=False, indent=2)


def _sanitize_topic_from_text(text: str, limit: int = 80) -> str:
	one_line = (text or "").replace("\n", " ").strip()
	if len(one_line) > limit:
		one_line = one_line[: limit - 1] + "…"
	return one_line or "Gündem Analizi"


def run_auto_service(client: tweepy.Client) -> None:
	"""
	Run forever: find candidates, analyze replies, generate pie chart, optionally post, and persist processed ids.
	"""
	query = os.getenv("CANDIDATE_QUERY") or "lang:tr -is:retweet -is:reply"
	min_likes = int(os.getenv("MIN_LIKES") or "2000")
	min_replies = int(os.getenv("MIN_REPLIES") or "500")
	interval_min = int(os.getenv("AUTO_INTERVAL_MINUTES") or "10")
	max_per_cycle = int(os.getenv("AUTO_MAX_PER_CYCLE") or "2")
	lang = os.getenv("SENTIMENT_LANG") or "tr"
	max_replies = int(os.getenv("ANALYSIS_MAX_REPLIES") or "700")
	auto_post = (os.getenv("AUTO_POST") or "false").lower() in {"1", "true", "yes"}

	api_v1 = None
	if auto_post:
		api_v1 = build_x_api_v1()

	processed = _load_processed_ids()

	while True:
		try:
			logging.info("Auto cycle started: query=%s likes>=%s replies>=%s", query, min_likes, min_replies)
			cands = find_candidate_tweets(client, query, min_likes, min_replies, max_results=50)
			done_this_cycle = 0

			for cid, like_c, reply_c, text in cands:
				if cid in processed:
					continue
				if done_this_cycle >= max_per_cycle:
					break

				topic = _sanitize_topic_from_text(text)
				replies = fetch_replies_for_tweet(client, cid, max_replies=max_replies, lang_filter=lang)
				analyzer = build_sentiment_analyzer(language=lang)
				labels = analyzer.analyze_many(replies)
				counts = aggregate_sentiments(labels)
				percentages = compute_percentages(counts)
				image_path = os.path.join("out", f"{cid}.png")
				side_labels = select_labels_by_text(text) or None
				render_pie_chart(image_path, counts, topic, labels_override=side_labels)
				total = sum(counts.values())
				status_text = format_result_tweet(topic, total, percentages, labels_override=side_labels)

				if auto_post:
					media_id = upload_image_and_get_media_id(api_v1, image_path)  # type: ignore[arg-type]
					resp = client.create_tweet(text=status_text, media_ids=[media_id])
					logging.info("Posted analysis for %s -> %s", cid, resp.data.get("id"))
				else:
					logging.info("Analysis ready for %s (not posted): %s", cid, image_path)

				processed.add(cid)
				_save_processed_ids(processed)
				done_this_cycle += 1

			logging.info("Auto cycle completed. Sleeping %s minutes.", interval_min)
			time.sleep(max(1, interval_min) * 60)

		except Exception as e:
			logging.exception("Auto service error: %s", e)
			# Backoff on error to avoid tight loops
			time.sleep(60)


def run_auto_once(client: tweepy.Client) -> None:
	"""
	Run one cycle only: pick the best candidate and post (if enabled).
	"""
	query = os.getenv("CANDIDATE_QUERY") or "lang:tr -is:retweet -is:reply"
	min_likes = int(os.getenv("MIN_LIKES") or "2000")
	min_replies = int(os.getenv("MIN_REPLIES") or "500")
	lang = os.getenv("SENTIMENT_LANG") or "tr"
	max_replies = int(os.getenv("ANALYSIS_MAX_REPLIES") or "700")
	auto_post = (os.getenv("AUTO_POST") or "false").lower() in {"1", "true", "yes"}

	api_v1 = None
	if auto_post:
		api_v1 = build_x_api_v1()

	processed = _load_processed_ids()
	cands = find_candidate_tweets(client, query, min_likes, min_replies, max_results=50)
	for cid, like_c, reply_c, text in cands:
		if cid in processed:
			continue
		topic = _sanitize_topic_from_text(text)
		replies = fetch_replies_for_tweet(client, cid, max_replies=max_replies, lang_filter=lang)
		analyzer = build_sentiment_analyzer(language=lang)
		labels = analyzer.analyze_many(replies)
		counts = aggregate_sentiments(labels)
		percentages = compute_percentages(counts)
		image_path = os.path.join("out", f"{cid}.png")
		side_labels = select_labels_by_text(text) or None
		render_pie_chart(image_path, counts, topic, labels_override=side_labels)
		total = sum(counts.values())
		status_text = format_result_tweet(topic, total, percentages, labels_override=side_labels)

		if auto_post:
			media_id = upload_image_and_get_media_id(api_v1, image_path)  # type: ignore[arg-type]
			resp = client.create_tweet(text=status_text, media_ids=[media_id])
			logging.info("Posted analysis for %s -> %s", cid, resp.data.get("id"))
		else:
			logging.info("Analysis ready for %s (not posted): %s", cid, image_path)

		processed.add(cid)
		_save_processed_ids(processed)
		break


def configure_logging(verbosity: int) -> None:
	level = logging.WARNING
	if verbosity == 1:
		level = logging.INFO
	elif verbosity >= 2:
		level = logging.DEBUG
	logging.basicConfig(
		level=level,
		format="%(asctime)s | %(levelname)-8s | %(message)s",
		datefmt="%H:%M:%S",
	)
	# Optional file logging
	log_file = os.getenv("LOG_FILE")
	if log_file:
		handler = logging.FileHandler(log_file, encoding="utf-8")
		handler.setLevel(level)
		formatter = logging.Formatter(fmt="%(asctime)s | %(levelname)-8s | %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
		handler.setFormatter(formatter)
		logging.getLogger().addHandler(handler)


def parse_args(argv: List[str]) -> argparse.Namespace:
	parser = argparse.ArgumentParser(description="Simple X (Twitter) bot runner")
	parser.add_argument("-v", "--verbose", action="count", default=0, help="Increase verbosity (-v, -vv)")

	subparsers = parser.add_subparsers(dest="command", required=True)

	sp_post = subparsers.add_parser("post", help="Post a new tweet")
	sp_post.add_argument("text", type=str, help="Tweet text")

	sp_reply = subparsers.add_parser("reply", help="Reply to a tweet")
	sp_reply.add_argument("tweet_id", type=str, help="Tweet ID to reply to")
	sp_reply.add_argument("text", type=str, help="Reply text")

	sp_search = subparsers.add_parser("search", help="Search recent tweets")
	sp_search.add_argument("query", type=str, help='Query, e.g. "python lang:en -is:retweet"')
	sp_search.add_argument("--max-results", type=int, default=10, help="Max results (10-100)")

	sp_stream = subparsers.add_parser("stream", help="Run filtered stream using STREAM_RULE in env")
	sp_stream.add_argument("--rule", type=str, default=None, help="Override STREAM_RULE from env")

	sp_demo = subparsers.add_parser("demo", help="Demo: optionally post on start if DEMO_POST_ON_START=true")
	sp_demo.add_argument("--text", type=str, default="Hello from the bot!", help="Text to post if enabled")

	sp_find = subparsers.add_parser("find-candidates", help="Find high engagement tweets")
	sp_find.add_argument("--query", type=str, default=None, help="Search query; defaults to env CANDIDATE_QUERY")
	sp_find.add_argument("--min-likes", type=int, default=None, help="Minimum like count")
	sp_find.add_argument("--min-replies", type=int, default=None, help="Minimum reply count")
	sp_find.add_argument("--max-results", type=int, default=50, help="Max tweets to fetch (<=100)")

	sp_analyze = subparsers.add_parser("analyze", help="Analyze replies sentiment for a tweet")
	sp_analyze.add_argument("tweet", type=str, help="Tweet URL or ID")
	sp_analyze.add_argument("--topic", type=str, default="Gündem Analizi", help="Topic to display in result")
	sp_analyze.add_argument("--lang", type=str, default=None, help="Filter replies by language (e.g., tr)")
	sp_analyze.add_argument("--max-replies", type=int, default=500, help="Max replies to analyze")
	sp_analyze.add_argument("--image", type=str, default="out/last_result.png", help="Output image path")
	sp_analyze.add_argument("--post", action="store_true", help="Post result tweet with image")

	sp_auto = subparsers.add_parser("auto", help="Run auto service loop (24/7)")
	# uses env for settings

	sp_auto_once = subparsers.add_parser("auto-once", help="Run one analysis/post cycle and exit")

	return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
	if argv is None:
		argv = sys.argv[1:]

	args = parse_args(argv)
	configure_logging(args.verbose)

	load_environment()

	client = build_x_client()

	if args.command == "post":
		post_tweet(client, args.text)
		return 0

	if args.command == "reply":
		reply_to_tweet(client, args.text, args.tweet_id)
		return 0

	if args.command == "search":
		tweets = search_recent_tweets(client, args.query, max_results=args.max_results)
		for t in tweets:
			print(f"{t.id} | {getattr(t, 'created_at', '')} | {getattr(t, 'text', '')}")
		return 0

	if args.command == "stream":
		bearer_token = get_env_var("X_BEARER_TOKEN")
		rule_value = args.rule or os.getenv("STREAM_RULE") or "python"
		run_stream(bearer_token, client, rule_value)
		return 0

	if args.command == "demo":
		should_post = (os.getenv("DEMO_POST_ON_START") or "false").lower() in {"1", "true", "yes"}
		if should_post:
			post_tweet(client, args.text)
		else:
			logging.info("DEMO_POST_ON_START is not true; nothing to do.")
		return 0

	if args.command == "find-candidates":
		query = args.query or os.getenv("CANDIDATE_QUERY") or "lang:tr -is:retweet -is:reply"
		min_likes = args.min_likes or int(os.getenv("MIN_LIKES") or "2000")
		min_replies = args.min_replies or int(os.getenv("MIN_REPLIES") or "500")
		cands = find_candidate_tweets(
			client=client,
			query=query,
			min_likes=min_likes,
			min_replies=min_replies,
			max_results=args.max_results,
		)
		for cid, like_c, reply_c, text in cands:
			print(f"{cid} | 👍 {like_c} | 💬 {reply_c} | {text[:80].replace('\\n',' ')}")
		return 0

	if args.command == "analyze":
		tweet_id = extract_tweet_id(args.tweet)
		lang_filter = args.lang or os.getenv("SENTIMENT_LANG") or None
		replies = fetch_replies_for_tweet(client, tweet_id, max_replies=args.max_replies, lang_filter=lang_filter)
		analyzer = build_sentiment_analyzer(language=lang_filter or "tr")
		labels = analyzer.analyze_many(replies)
		counts = aggregate_sentiments(labels)
		percentages = compute_percentages(counts)

		root_text = fetch_tweet_text(client, tweet_id) or ""
		side_labels = select_labels_by_text(root_text) or None
		render_pie_chart(args.image, counts, args.topic, labels_override=side_labels)

		total = sum(counts.values())
		text = format_result_tweet(args.topic, total, percentages, labels_override=side_labels)

		print(text)
		print(f"Image saved: {args.image}")

		if args.post:
			api_v1 = build_x_api_v1()
			media_id = upload_image_and_get_media_id(api_v1, args.image)
			resp = client.create_tweet(text=text, media_ids=[media_id])
			print(f"Posted: {resp.data.get('id')}")
		return 0

	if args.command == "auto":
		run_auto_service(client)
		return 0

	if args.command == "auto-once":
		run_auto_once(client)
		return 0

	return 0


if __name__ == "__main__":
	raise SystemExit(main())


