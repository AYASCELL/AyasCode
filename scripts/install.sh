#!/usr/bin/env bash
# AyasCode Linux / macOS Kurulum Betiği
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

echo ""
echo "=========================================================="
echo "          AyasCode CLI Kurulum Sihirbazı (Unix)           "
echo "=========================================================="
echo ""

echo "[AyasCode] Çalışma dizini: $REPO_DIR"

# 1. Python tespiti
PYTHON_BIN=""
for py in python3 python; do
  if command -v "$py" >/dev/null 2>&1; then
    VER=$("$py" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")' 2>/dev/null || echo "")
    MAJOR=$(echo "$VER" | cut -d'.' -f1)
    MINOR=$(echo "$VER" | cut -d'.' -f2)
    if [ -n "$MAJOR" ] && [ -n "$MINOR" ] && [ "$MAJOR" -ge 3 ] && [ "$MINOR" -ge 10 ]; then
      PYTHON_BIN="$py"
      echo "[✓] Uyumlu Python bulundu: $py ($VER)"
      break
    fi
  fi
done

if [ -z "$PYTHON_BIN" ]; then
  echo "[✗] Hata: Python 3.10 veya daha güncel bir sürüm bulunamadı!"
  echo "Lütfen Python 3.10+ yükleyin: https://www.python.org/downloads/"
  exit 1
fi

chmod +x "$REPO_DIR/ayascode.sh"

# 2. Global Sembolik Bağlantı Kurulumu (~/.local/bin/ayascode)
BIN_DIR="$HOME/.local/bin"
mkdir -p "$BIN_DIR"

ln -sf "$REPO_DIR/ayascode.sh" "$BIN_DIR/ayascode"
echo "[✓] Sembolik bağlantı oluşturuldu: $BIN_DIR/ayascode"

# PATH kontrolü
case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *)
    echo "[!] Not: '$BIN_DIR' dizini geçerli PATH ortam değişkeninizde bulunmuyor."
    echo "    Terminal profilinize (~/.bashrc veya ~/.zshrc) şunu ekleyebilirsiniz:"
    echo "    export PATH=\"\$HOME/.local/bin:\$PATH\""
    ;;
esac

# 3. İsteğe bağlı pip geliştirici paketi
if "$PYTHON_BIN" -m pip --version >/dev/null 2>&1; then
  echo "[AyasCode] Pip tespit edildi; yerel paket eşleniyor..."
  "$PYTHON_BIN" -m pip install -e "$REPO_DIR" --no-deps --quiet 2>/dev/null || true
fi

# 4. Sistem Kontrolü (--doctor)
echo ""
echo "[AyasCode] Sistem kontrolü çalıştırılıyor..."
"$PYTHON_BIN" "$REPO_DIR/ayascode.py" --doctor
EXIT_CODE=$?

echo ""
if [ $EXIT_CODE -eq 0 ]; then
  echo "=========================================================="
  echo "               Şimdi Ne Yapmanız Gerekiyor?               "
  echo "=========================================================="
  echo "1. 'ayascode --doctor' ile kontrol edin."
  echo "2. Bir API anahtarı tanımlayın:"
  echo "   - AyasCode içinde:   /key <api-anahtarınız>"
  echo "   - Veya ortam değişkeni: export OPENAI_API_KEY=\"anahtarınız\""
  echo "   - Veya yerel Ollama: /provider ollama"
  echo "3. 'ayascode' komutuyla geliştirmeye başlayın!"
  echo "4. Vazgeçerseniz kaldırmak için: bash scripts/uninstall.sh --wipe"
  echo "=========================================================="
  echo ""
fi
