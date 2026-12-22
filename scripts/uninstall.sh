#!/usr/bin/env bash
# AyasCode Linux / macOS Kaldırma (Uninstall) Betiği
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

KEEP_CONFIG=false
WIPE=false
FORCE=false

for arg in "$@"; do
  case "$arg" in
    --keep-config) KEEP_CONFIG=true ;;
    --wipe) WIPE=true ;;
    -y|--force|-f) FORCE=true ;;
  esac
done

echo ""
echo "=========================================================="
echo "         AyasCode CLI Kaldırma Sihirbazı (Unix)           "
echo "=========================================================="
echo ""

# 1. Sembolik bağlantının kaldırılması
BIN_LINK="$HOME/.local/bin/ayascode"
if [ -L "$BIN_LINK" ] || [ -f "$BIN_LINK" ]; then
  rm -f "$BIN_LINK"
  echo "[✓] Sembolik bağlantı silindi: $BIN_LINK"
else
  echo "[AyasCode] '$BIN_LINK' sembolik bağlantısı bulunamadı veya zaten silinmiş."
fi

# 2. Pip paketinin kaldırılması
for py in python3 python; do
  if command -v "$py" >/dev/null 2>&1; then
    if "$py" -m pip show ayascode >/dev/null 2>&1; then
      echo "[AyasCode] Pip paketi bulundu; kaldırılıyor..."
      "$py" -m pip uninstall -y ayascode >/dev/null 2>&1 || true
      echo "[✓] Pip paketi kaldırıldı."
      break
    fi
  fi
done

# 3. Yapılandırma ve Veri Temizliği
CONFIG_DIR="$HOME/.ayascode"
WORKSPACE_BACKUPS="$REPO_DIR/.ayascode"

SHOULD_DELETE=false
if [ "$WIPE" = true ]; then
  SHOULD_DELETE=true
elif [ "$KEEP_CONFIG" = true ]; then
  SHOULD_DELETE=false
else
  if [ "$FORCE" = true ] || [ ! -t 0 ]; then
    SHOULD_DELETE=false
    echo "[AyasCode] Etkileşimsiz mod: Yapılandırma ve API anahtarları korundu (--wipe ile silebilirsiniz)."
  else
    read -r -p "Kayıtlı API anahtarlarınızı ve AyasCode ayarlarınızı da silmek istiyor musunuz? (e/H): " response
    case "$response" in
      [eE][vV][eE][tT]|[eE]|[yY][eE][sS]|[yY]) SHOULD_DELETE=true ;;
      *) SHOULD_DELETE=false ;;
    esac
  fi
fi

# Güvenli Dizin Silme Fonksiyonu
safe_remove_ayas_dir() {
  local target="$1"
  local label="$2"
  [ -z "$target" ] && return 0
  [ ! -e "$target" ] && return 0

  local resolved
  resolved="$(cd "$target" 2>/dev/null && pwd || echo "$target")"

  # 1. Kök ve ev dizini engeli
  if [ "$resolved" = "/" ] || [ "$resolved" = "$HOME" ]; then
    echo "[HATA] Kritik Güvenlik Engeli: Kök veya ana ev dizini silinemez: $resolved"
    return 1
  fi

  # 2. Antigravity, agy, .gemini kara listesi
  local norm
  norm="$(echo "$resolved" | tr '[:upper:]' '[:lower:]')"
  case "$norm" in
    *antigravity*|*agy*|*.gemini*|*.claude*|*.cursor*)
      echo "[HATA] Kritik Güvenlik Engeli: Korunan araç dizini silinemez: $resolved"
      return 1
      ;;
  esac

  # 3. Yalnızca AyasCode veya .ayascode ile biten dizinler
  local leaf
  leaf="$(basename "$resolved")"
  if [ "$leaf" != ".ayascode" ] && [ "$leaf" != "AyasCode" ]; then
    echo "[HATA] Kritik Güvenlik Engeli: Yalnızca AyasCode dizinleri silinebilir: $resolved"
    return 1
  fi

  rm -rf "$resolved"
  echo "[✓] $label silindi: $resolved"
}

if [ "$SHOULD_DELETE" = true ]; then
  echo "[AyasCode] Yapılandırma dosyaları siliniyor..."
  safe_remove_ayas_dir "$CONFIG_DIR" "Uygulama verileri"
  safe_remove_ayas_dir "$WORKSPACE_BACKUPS" "Yedekler"
else
  echo "[AyasCode] Yapılandırma ve API anahtarları korundu: $CONFIG_DIR"
fi

echo ""
echo "=========================================================="
echo "            AyasCode Kaldırma Tamamlandı!                 "
echo "=========================================================="
echo "• 'ayascode' komutu sistemden kaldırıldı."
if [ "$SHOULD_DELETE" = true ]; then
  echo "• Tüm yapılandırma ve anahtar dosyaları temizlendi."
else
  echo "• Yeniden kurmak isterseniz ayarlarınız korundu."
fi
echo "• Tekrar kurmak için: bash scripts/install.sh"
echo "=========================================================="
echo ""
