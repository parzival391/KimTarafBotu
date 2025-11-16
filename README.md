## X (Twitter) Bot - Quickstart (Windows)

Bu repo, X (Twitter) API v2 ile basit bir bot çatısı içerir. Komut satırından tweet atma, yanıtlama, arama ve filtreli akışı (stream) çalıştırabilirsiniz.

### 1) Gerekli bilgileri hazırlayın
- X Developer hesabınızda bir uygulama oluşturun.
- Gerekli anahtarları alın:
  - X_BEARER_TOKEN
  - X_API_KEY
  - X_API_SECRET
  - X_ACCESS_TOKEN
  - X_ACCESS_TOKEN_SECRET
  - (Opsiyonel) BOT_OWNER_USERNAME

### 2) Ortam değişkenlerini ayarlayın
`env.example` dosyasını `.env` olarak kopyalayın ve değerleri doldurun.

### 3) Sanal ortam ve bağımlılıklar
PowerShell açın:

```powershell
cd C:\Users\pc\Desktop\KimTarafBotu
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install --upgrade pip
pip install -r requirements.txt
```

### 4) Komutlar

- Tweet at:

```powershell
python .\src\main_bot.py post "Merhaba X!"
```

- Yanıt ver:

```powershell
python .\src\main_bot.py reply 1234567890123456789 "Cevap metni"
```

- Arama yap:

```powershell
python .\src\main_bot.py search "python lang:tr -is:retweet" --max-results 20
```

- Filtreli akışı başlat (env içindeki `STREAM_RULE` kullanılacak):

```powershell
python .\src\main_bot.py stream
```

- Demo (çalıştırınca otomatik tweet atmasını istiyorsanız `.env` içinde `DEMO_POST_ON_START=true`):

```powershell
python .\src\main_bot.py demo --text "Bot'tan selam!"
```

### Notlar
- Yazma (post/yanıt) işlemleri için uygun API erişim katmanı gerekir.
- Stream kuralları v2 sorgu sözdizimini kullanır (ör: `keyword lang:en -is:retweet`).
- Gerekirse komutlara yeni özellikler eklenebilir (beğeni, retweet vb.).

### 5) 24/7 Çalıştırma (Auto Service)

- Otomatik döngü başlat (env ayarlarını kullanır):

```powershell
python .\src\main_bot.py auto
```

- Tek seferlik döngü (cron/CI için uygun):

```powershell
python .\src\main_bot.py auto-once
```

- `.env` ayarları:
  - `AUTO_POST` (true/false): Analizleri otomatik paylaş.
  - `AUTO_INTERVAL_MINUTES`: Döngüler arası bekleme (varsayılan 10).
  - `AUTO_MAX_PER_CYCLE`: Her döngüde en fazla kaç analiz.
  - `ANALYSIS_MAX_REPLIES`: Analizde işlenecek maksimum yorum sayısı.
  - `CANDIDATE_QUERY`, `MIN_LIKES`, `MIN_REPLIES`, `SENTIMENT_LANG`: Aday ve analiz varsayılanları.
  - `SIDE_LABELS_SET`: `EVET_HAYIR`, `DOGRU_YANLIS`, `DESTEK_KARSI`, `GENERIC`
  - `SIDE_LABEL_POSITIVE`, `SIDE_LABEL_NEGATIVE`, `SIDE_LABEL_NEUTRAL`: Özel etiketler (GENERIC seçildiğinde kullanılabilir)

- İşlenen tweet’ler `data/processed.json` içine kaydedilir; tekrar analiz edilmez.

#### Windows Task Scheduler ile otomatik başlatma

PowerShell’i yönetici olarak açın ve aşağıdaki örneği kendi kullanıcı adınıza ve yollarınıza göre düzenleyin:

```powershell
$Action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -WindowStyle Hidden -Command `"`"cd C:\Users\pc\Desktop\KimTarafBotu; .\.venv\Scripts\Activate.ps1; python .\src\main_bot.py auto`"`""
$Trigger = New-ScheduledTaskTrigger -AtLogOn
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName "KimTarafBotu-Auto" -Action $Action -Trigger $Trigger -Settings $Settings -Description "24/7 Kim Tarafında Botu"
```

Başlarken test için manuel çalıştırabilirsiniz:

```powershell
Start-ScheduledTask -TaskName "KimTarafBotu-Auto"
```

#### Bilgisayar kapalıyken (bulut) çalışma

Saatte 1 kez çalıştırmak için bir bulut görev zamanlayıcı kullanabilirsiniz:
- GitHub Actions (önerilen, kolay kurulum): Depoya push’ladıktan sonra repo Secrets kısmına X API anahtarlarını ekleyin ve şu workflow’u oluşturun:

```yaml
name: KimTarafBotu hourly
on:
  schedule:
    - cron: "0 * * * *"  # her saat
  workflow_dispatch:
jobs:
  run:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.11"
      - run: pip install -r requirements.txt
      - name: Create .env
        run: |
          cat > .env << 'EOF'
          X_BEARER_TOKEN=${{ secrets.X_BEARER_TOKEN }}
          X_API_KEY=${{ secrets.X_API_KEY }}
          X_API_SECRET=${{ secrets.X_API_SECRET }}
          X_ACCESS_TOKEN=${{ secrets.X_ACCESS_TOKEN }}
          X_ACCESS_TOKEN_SECRET=${{ secrets.X_ACCESS_TOKEN_SECRET }}
          AUTO_POST=true
          SENTIMENT_LANG=tr
          CANDIDATE_QUERY=lang:tr -is:retweet -is:reply
          MIN_LIKES=2000
          MIN_REPLIES=500
          SIDE_LABELS_SET=DOGRU_YANLIS
          EOF
      - run: python src/main_bot.py auto-once
```

- Alternatif: Heroku/Render/Railway cron job, AWS Lambda + EventBridge, küçük bir VPS (cron + `python src/main_bot.py auto-once`).


