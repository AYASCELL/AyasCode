# AyasCode

Sıfır bağımlılıklı, çift modlu (build/plan) terminal yapay zekâ kodlama ajanı.

## Kurulum

Kaynaktan:

```bash
pip install .
pip install ".[tui]"   # isteğe bağlı: prompt_toolkit tabanlı gelişmiş TUI
```

Kurulum betikleriyle (Windows / Linux / macOS):

```bash
bash scripts/install.sh
```

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install.ps1
```

GitHub release'teki wheel ile:

```bash
pip install https://github.com/AYASCELL/AyasCode/releases/download/v1.0.0/ayascode-1.0.0-py3-none-any.whl
```

## Çalıştırma

Kurulduysa `ayascode`, kurmadan doğrudan `python ayascode.py` kullanılabilir.

```bash
ayascode                                # etkileşimli REPL/TUI
ayascode --help                         # tüm CLI seçenekleri
ayascode -v                             # sürüm
ayascode --doctor                       # sistem ve sağlayıcı kontrolleri
ayascode --mode plan                    # salt-okunur modda başlat
ayascode --no-tui                       # sade terminal modu (--simple)
ayascode -p "dosyaları listele"         # one-shot prompt, çalışır ve çıkar
ayascode "README'yi özetle"             # positional prompt
ayascode --provider gemini --model gemini-3.6-flash
```

## API Bağlama

En kolay yol: `ayascode` başlatıp `/connect` yazın. Sihirbaz sağlayıcıyı seçtirir, API anahtarını alır, modeli seçtirir ve bağlantıyı test eder.

Komut satırından veya REPL içinden:

```text
/provider gemini            # sağlayıcıyı değiştir (argümansız listeler)
/key AIza...                # aktif sağlayıcının API anahtarını kaydet
/model gemini-3.6-flash     # model seç (argümansız model listesi/sihirbazı)
/baseurl http://localhost:8000/v1   # özel OpenAI-uyumlu endpoint
/test                       # aktif bağlantıyı ve gecikmeyi test et
```

Ortam değişkenleri (config'deki anahtardan önce gelir):

```bash
export GEMINI_API_KEY="..."       # Windows PowerShell: $env:GEMINI_API_KEY="..."
export OPENAI_API_KEY="..."
export ANTHROPIC_API_KEY="..."
export OPENROUTER_API_KEY="..."
export GROQ_API_KEY="..."
export DEEPSEEK_API_KEY="..."
export COMMANDCODE_API_KEY="..."  # alias: CMD_API_KEY
```

Örnek: Gemini API anahtarını ortam değişkeniyle verip başlatmak:

```bash
ayascode --provider gemini --model gemini-3.6-flash
```

Yerel/ücretsiz sağlayıcılar (API anahtarı gerekmez):

```text
/provider ollama            # http://localhost:11434/v1
/provider lmstudio          # http://localhost:1234/v1
```

Desteklenen sağlayıcılar: `commandcode`, `openrouter`, `openai`, `anthropic`, `gemini`, `groq`, `deepseek`, `mistral`, `xai`, `together`, `fireworks`, `perplexity`, `cerebras`, `sambanova`, `nvidia`, `cohere`, `github`, `huggingface`, `siliconflow`, `dashscope`, `ollama`, `lmstudio`, `custom`.

API anahtarları ve ayarlar şurada saklanır: Windows `%LOCALAPPDATA%\AyasCode\config.json`, Linux/macOS `~/.ayascode/config.json`.

## REPL Komutları

| Komut | Açıklama |
| --- | --- |
| `/help` | Komut listesi |
| `/connect` | Sağlayıcı, API anahtarı ve model kurulum sihirbazı |
| `/provider <ad>` | Sağlayıcı değiştir |
| `/model <ad>` | Model değiştir |
| `/key <anahtar>` | API anahtarını kaydet |
| `/baseurl <url>` | Özel endpoint adresi |
| `/test` | Bağlantı ve gecikme testi |
| `/disconnect` | Kayıtlı anahtarları sil ve bağlantıyı kapat |
| `/mode <build\|plan>` | Çalışma modunu değiştir |
| `/status` | Oturum, config ve token durumu |
| `/theme <gold\|night\|matrix>` | Renk teması |
| `/sessions`, `/session new\|load\|rename` | Oturum yönetimi |
| `/diff` | Çalışma ağacı değişiklik özeti |
| `/skill`, `/todo`, `/clear`, `/exit` | Beceriler, görev planı, temizleme, çıkış |

## Modlar

- `build`: tam yetkili (dosya oluşturma, düzenleme, komut)
- `plan`: salt-okunur (mimari analiz ve inceleme, keyfi kod çalıştırma engellenir)

## Geliştirme

```bash
python -m unittest discover -s tests
```

## Lisans

MIT — ayrıntılar için [LICENSE](LICENSE) dosyasına bakın.
