#!/usr/bin/env bash
# Gera o .deb do METREO a partir de um commit (ADR 0010).
#
# Uso: packaging/build-deb.sh [REF]      (padrão: HEAD)
# DIST: diretório de saída (padrão: dist/ na raiz do repositório).
# Precisa de git, uv, dpkg-deb e um Python 3.14.
set -euo pipefail
umask 022

ref=${1:-HEAD}
root=$(git -C "$(dirname "${BASH_SOURCE[0]}")" rev-parse --show-toplevel)
dist=${DIST:-$root/dist}
sha=$(git -C "$root" rev-parse --verify --quiet "$ref^{commit}") || {
    echo "build-deb: o commit '$ref' não existe" >&2
    exit 1
}
epoch=$(git -C "$root" log -1 --no-show-signature --format=%ct "$sha")

work=$(mktemp -d "${TMPDIR:-/tmp}/metreo-deb.XXXXXX")
trap 'rm -rf "$work"' EXIT

# Só o que está no commit entra: mudança pendente e arquivo não versionado ficam de fora.
mkdir "$work/source"
git -C "$root" -c core.autocrlf=false -c core.eol=lf archive "$sha" -- src pyproject.toml uv.lock |
    tar -x -C "$work/source"

python=$(uv python find --system 3.14)
base=$("$python" -I -c 'import sys, tomllib
print(tomllib.load(open(sys.argv[1], "rb"))["project"]["version"])' "$work/source/pyproject.toml")
version="$base+git$(date -u -d "@$epoch" +%Y%m%d.%H%M%S).${sha:0:12}"

stage=$work/stage
lib=$stage/usr/lib/metreo
site=$lib/lib/python3.14/site-packages
mkdir -p "$site" "$lib/bin" "$stage/usr/bin" "$stage/usr/share/doc/metreo" "$stage/DEBIAN"

# O --frozen não acusa um lock desatualizado: a conferência vem antes.
uv lock --check --directory "$work/source" --python "$python"
uv export --frozen --no-dev --no-emit-project --quiet --directory "$work/source" \
    --output-file "$work/requirements.txt"
uv pip install --target "$site" --require-hashes --no-build --no-deps --link-mode copy \
    --python "$python" -r "$work/requirements.txt"

# Os executáveis das dependências não vão no pacote; o RECORD deixa de citá-los.
rm -rf "$site/bin" "$site/.lock"
find "$site" -path '*.dist-info/RECORD' -exec sed -i -e '/^\.\.\//d' -e '/^bin\//d' {} +

cp -R "$work/source/src/metreo" "$site/metreo"

compiled=$(find "$site" \( -name '*.so' -o -name '*.so.*' \) -printf '%P\n')
if [ -n "$compiled" ]; then
    echo "build-deb: há código compilado, e o pacote é 'Architecture: all':" >&2
    echo "$compiled" >&2
    exit 1
fi

# O usuário comum não grava cache em /usr/lib: os .pyc vão no pacote, sem o caminho do build.
(cd "$work" && env -i PYTHONHASHSEED=0 "$python" -P -m compileall -q \
    --invalidation-mode unchecked-hash -s "$stage" -p / "$site")

printf 'home = /usr/bin\ninclude-system-site-packages = false\n' >"$lib/pyvenv.cfg"
ln -s /usr/bin/python3.14 "$lib/bin/python"
cat >"$lib/bin/metreo" <<'EOF'
#!/usr/lib/metreo/bin/python -I
import sys

from metreo.interfaces.cli.main import main

sys.exit(main())
EOF
ln -s /usr/lib/metreo/bin/metreo "$stage/usr/bin/metreo"

cat >"$stage/usr/share/doc/metreo/copyright" <<'EOF'
METREO — AI Resource Intelligence

A licença do METREO ainda não foi definida. Este pacote não concede permissão de
redistribuição.

As dependências incluídas mantêm as próprias licenças, descritas nos diretórios
*.dist-info de /usr/lib/metreo/lib/python3.14/site-packages/.
EOF

cat >"$stage/DEBIAN/prerm" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = remove ]; then
    echo 'metreo: o estado em $XDG_STATE_HOME/metreo foi mantido; quem instalou a captura do Claude Code devia ter rodado `metreo claude uninstall` antes'
fi
EOF

find "$stage" -type d -exec chmod 755 {} +
find "$stage" -type f -exec chmod 644 {} +
chmod 755 "$lib/bin/metreo" "$stage/DEBIAN/prerm"

size=$(find "$stage/usr" -type f -printf '%s\n' | awk '{ total += $1 } END { print int((total + 1023) / 1024) }')
cat >"$stage/DEBIAN/control" <<EOF
Package: metreo
Version: $version
Architecture: all
Maintainer: METREO <noreply@metreo.invalid>
Installed-Size: $size
Depends: python3 (>= 3.14), python3 (<< 3.15), python3.14
Recommends: ca-certificates, libsecret-tools, python3-gi
Suggests: gir1.2-ayatanaappindicator3-0.1
Section: utils
Priority: optional
Description: METREO - AI Resource Intelligence
 Monitoramento local do consumo de recursos de inteligência artificial:
 linha de comando, painel no terminal e indicador no GNOME.
EOF
chmod 644 "$stage/DEBIAN/control"

find "$stage" -exec touch -h -d "@$epoch" {} +
name=metreo_${version}_all.deb
SOURCE_DATE_EPOCH=$epoch dpkg-deb --root-owner-group --build "$stage" "$work/$name" >/dev/null

# O .deb só chega à saída depois de pronto.
mkdir -p "$dist"
mv "$work/$name" "$dist/$name"
echo "$dist/$name"
