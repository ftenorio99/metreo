#!/usr/bin/env bash
# Verifica o .deb num clone descartável e num contêiner limpo (ADR 0010).
# Precisa de git, make, uv, dpkg-deb, python3 e Docker, com rede para o PyPI e o apt.
set -euo pipefail

image=ubuntu:26.04@sha256:a8417def3fc37c2d8cf513fe69ef871d415a45a27847779fae461c5047710edd
root=$(git -C "$(dirname "${BASH_SOURCE[0]}")" rev-parse --show-toplevel)
work=$(mktemp -d "${TMPDIR:-/tmp}/metreo-verify.XXXXXX")
container=
cleanup() {
    [ -z "$container" ] || docker rm -f "$container" >/dev/null || true
    rm -rf "$work"
}
trap cleanup EXIT
unset DIST REF MAKEFLAGS MFLAGS MAKEOVERRIDES

fail() {
    echo "FALHOU: $*" >&2
    exit 1
}

repo=$work/repo
git clone -q "$root" "$repo"
head=$(git -C "$root" rev-parse HEAD)
git -C "$repo" checkout -q --detach "$head"
old=$(git -C "$repo" rev-parse 'HEAD^')

project_version() {
    git -C "$repo" show "$1:pyproject.toml" |
        python3 -c 'import sys, tomllib; print(tomllib.loads(sys.stdin.read())["project"]["version"])'
}

expected_version() {
    local date sha
    sha=$(git -C "$repo" rev-parse "$1^{commit}")
    date=$(TZ=UTC0 git -C "$repo" log -1 --format=%cd --date=format-local:%Y%m%d.%H%M%S "$sha")
    echo "$(project_version "$1")+git$date.${sha:0:12}"
}

ca1_package_version_and_source() {
    # Uma mudança pendente e um arquivo não versionado não podem entrar.
    echo '# nao-commitado' >>"$repo/src/metreo/__init__.py"
    echo '# nao-versionado' >"$repo/src/metreo/zz_untracked.py"
    make -C "$repo" --no-print-directory deb
    new_version=$(expected_version "$head")
    new_deb=$repo/dist/metreo_${new_version}_all.deb
    [ -f "$new_deb" ] || fail "não há $new_deb: $(ls "$repo/dist")"
    dpkg-deb -x "$new_deb" "$work/root"
    [ ! -e "$work/root/usr/lib/metreo/lib/python3.14/site-packages/metreo/zz_untracked.py" ] ||
        fail "o arquivo não versionado entrou no pacote"
    ! grep -rq 'nao-commitado' "$work/root" || fail "a mudança não commitada entrou no pacote"
    git -C "$repo" checkout -q -- src
    rm "$repo/src/metreo/zz_untracked.py"

    make -C "$repo" --no-print-directory deb REF="$old"
    old_version=$(expected_version "$old")
    old_deb=$repo/dist/metreo_${old_version}_all.deb
    [ -f "$old_deb" ] || fail "não há $old_deb"

    local before
    before=$(ls "$repo/dist")
    ! make -C "$repo" --no-print-directory deb REF=ref-inexistente || fail "REF inexistente passou"
    [ "$(ls "$repo/dist")" = "$before" ] || fail "REF inexistente deixou arquivo em dist/"
}

ca2_reproducible_build() {
    local abbrev
    for abbrev in 7 20; do
        mkdir -p "$work/tmp-$abbrev"
        GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.abbrev GIT_CONFIG_VALUE_0=$abbrev \
            TMPDIR=$work/tmp-$abbrev make -C "$repo" --no-print-directory deb \
            DIST="$work/dist-$abbrev"
    done
    cmp "$work"/dist-7/*.deb "$work"/dist-20/*.deb || fail "os dois builds diferem"
}

# Commita no clone a mudança feita por "$@" e espera que o build falhe pela causa "$cause".
expect_build_failure() {
    local cause=$1 sha
    shift
    (cd "$repo" && "$@")
    git -C "$repo" -c user.name=verify -c user.email=verify@localhost commit -qam verificacao
    sha=$(git -C "$repo" rev-parse HEAD)
    git -C "$repo" reset -q --hard "$head"
    if UV_CACHE_DIR=$work/uv-cache-negativo make -C "$repo" --no-print-directory deb \
        REF="$sha" DIST="$work/dist-negativo" >"$work/negative.log" 2>&1; then
        fail "o build passou quando devia falhar: $cause"
    fi
    grep -q "$cause" "$work/negative.log" || {
        cat "$work/negative.log" >&2
        fail "o build falhou por outra causa, e não por: $cause"
    }
    [ ! -e "$work/dist-negativo" ] || fail "o build que falhou deixou saída"
}

add_dependency() {
    sed -i 's/^\( *\)"textual>=8.2.8,<9",$/&\n\1"markupsafe",/' pyproject.toml
    grep -q markupsafe pyproject.toml
}

add_compiled_dependency() {
    add_dependency
    uv lock
}

corrupt_hashes() {
    python3 - <<'EOF'
import re
from pathlib import Path

lock = Path("uv.lock")
head, *blocks = lock.read_text().split("[[package]]")
blocks = [
    re.sub(r"sha256:[0-9a-f]{64}", "sha256:" + "0" * 64, block)
    if '\nname = "textual"\n' in block
    else block
    for block in blocks
]
lock.write_text("[[package]]".join([head, *blocks]))
EOF
}

ca3_locked_dependencies() {
    git -C "$repo" show "$head:uv.lock" >"$work/uv.lock"
    python3 - "$work/uv.lock" "$work/root/usr/lib/metreo/lib/python3.14/site-packages" <<'EOF'
import re
import sys
import tomllib
from pathlib import Path


def normalize(name):
    return re.sub(r"[-_.]+", "-", name).lower()


lock = tomllib.loads(Path(sys.argv[1]).read_text())
packages = {package["name"]: package for package in lock["package"]}
expected, seen, pending = {}, set(), [("metreo", ())]
while pending:
    name, extras = pending.pop()
    if (name, extras) in seen:
        continue
    seen.add((name, extras))
    package = packages[name]
    if name != "metreo":
        expected[normalize(name)] = package["version"]
    dependencies = list(package.get("dependencies", []))
    for extra in extras:
        dependencies += package.get("optional-dependencies", {}).get(extra, [])
    for dependency in dependencies:
        if "marker" in dependency:
            sys.exit(f"FALHOU: marcador não tratado na verificação: {dependency}")
        pending.append((dependency["name"], tuple(dependency.get("extra", []))))

installed = {}
for metadata in Path(sys.argv[2]).glob("*.dist-info/METADATA"):
    fields = dict(
        line.split(": ", 1)
        for line in metadata.read_text().split("\n\n")[0].splitlines()
        if ": " in line
    )
    installed[normalize(fields["Name"])] = fields["Version"]
if installed != expected or {"pytest", "ruff"} & installed.keys():
    sys.exit(f"FALHOU: instaladas {installed}, esperadas {expected}")
EOF
    expect_build_failure 'needs to be updated' add_dependency
    expect_build_failure 'Hash mismatch' corrupt_hashes
    expect_build_failure 'há código compilado' add_compiled_dependency
}

ca4_package_contents() {
    dpkg-deb --fsys-tarfile "$new_deb" >"$work/data.tar"
    python3 - "$work/data.tar" <<'EOF'
import sys
import tarfile

ROOTS = ("usr/lib/metreo", "usr/share/doc/metreo")
PARENTS = {"", "usr", "usr/bin", "usr/lib", "usr/share", "usr/share/doc"}
LINKS = {
    "usr/bin/metreo": "/usr/lib/metreo/bin/metreo",
    "usr/lib/metreo/bin/python": "/usr/bin/python3.14",
}
STATE = {"snapshot.json", "capture.json", "install.json", "health.json", "history.json"}

links = {}
with tarfile.open(sys.argv[1]) as archive:
    for member in archive:
        name = member.name.removeprefix(".").strip("/")
        parts = name.split("/")
        problem = None
        if (member.uid, member.gid) != (0, 0):
            problem = "dono diferente de root:root"
        elif member.issym():
            links[name] = member.linkname
        elif not (member.isreg() or member.isdir()):
            problem = "tipo não permitido"
        elif member.mode & 0o022:
            problem = "escrita para grupo ou outros"
        inside = any(name == root or name.startswith(root + "/") for root in ROOTS)
        if not (inside or name == "usr/bin/metreo" or (member.isdir() and name in PARENTS)):
            problem = "fora dos diretórios do pacote"
        if any(part.startswith(".env") or part == "tests" for part in parts):
            problem = "arquivo que não vai no pacote"
        if parts[-1] in STATE:
            problem = "estado do usuário"
        if problem:
            sys.exit(f"FALHOU: {name}: {problem}")
if links != LINKS:
    sys.exit(f"FALHOU: links: {links}")
EOF
    local path
    for path in "$work" "$root" metreo-deb.; do
        ! grep -rqaF -- "$path" "$work/root" || fail "o pacote contém o caminho de build: $path"
    done
}

# --- Contêiner ---------------------------------------------------------------

as_root() { docker exec -e DEBIAN_FRONTEND=noninteractive "$container" "$@"; }

# as_user <home> <passo> [argumentos]
as_user() {
    local home=$1
    shift
    docker exec -u 1000:1000 -w "$home" -e HOME="$home" -e XDG_STATE_HOME="$home/state" \
        -e LANG=C.UTF-8 "$container" /usr/bin/python3 -I /opt/verify/verify_installed.py "$@"
}

new_home() { docker exec -u 1000:1000 "$container" mktemp -d /tmp/home.XXXXXX; }

# apt_install <old|new> [opções do apt]
apt_install() {
    local which=$1
    shift
    as_root sh -c "cd /opt/$which && apt install -y $* ./metreo_*.deb" 2>&1
}

REMOVAL_LINE='metreo: o estado em $XDG_STATE_HOME/metreo foi mantido'

start_container() {
    container=$(docker run -d "$image" sleep infinity)
    as_root mkdir -p /opt/old /opt/new /opt/verify
    docker cp "$old_deb" "$container:/opt/old/"
    docker cp "$new_deb" "$container:/opt/new/"
    docker cp "$repo/packaging/verify_installed.py" "$container:/opt/verify/"
    as_root chmod -R a+rX /opt/old /opt/new /opt/verify
    as_root apt-get update
    apt_install old --no-install-recommends
    docker network disconnect bridge "$container"
}

ca10_upgrade_and_downgrade() {
    local home before log which options version commit
    home=$(new_home)
    as_user "$home" seed with-previous
    before=$(as_user "$home" fingerprint)
    for which in new old new; do
        options=--no-install-recommends
        version=$new_version
        commit=$head
        if [ "$which" = old ]; then
            options="$options --allow-downgrades"
            version=$old_version
            commit=$old
        fi
        log=$(apt_install "$which" "$options")
        echo "$log"
        ! grep -qF "$REMOVAL_LINE" <<<"$log" || fail "a troca de versão imprimiu a linha do remove"
        [ "$(as_root dpkg-query -W -f '${Version}' metreo)" = "$version" ] || fail "versão do dpkg"
        as_user "$home" ca10_installed_version "$(project_version "$commit")"
        [ "$(as_user "$home" fingerprint)" = "$before" ] || fail "o estado mudou"
    done
}

ca5_to_ca9_on_installed_package() {
    as_user "$(new_home)" ca5_command_and_version "$(project_version "$head")"
    as_user "$(new_home)" ca6_queries_without_network_or_state
    as_user "$(new_home)" ca7_tui_in_pseudo_terminal
    as_user "$(new_home)" ca8_indicator_without_gi
    as_root mkdir -p /usr/lib/python3/dist-packages/gi
    # Sem o `-i`, o `docker exec` não lê o heredoc.
    docker exec -i "$container" sh -c 'cat >/usr/lib/python3/dist-packages/gi/__init__.py' <<'EOF'
import json
import os
import sys

with open(os.path.join(os.environ["HOME"], "indicator-argv.json"), "w") as record:
    json.dump(sys.argv, record)
raise ImportError("gi falso da verificação")
EOF
    as_user "$(new_home)" ca8_indicator_python
    as_root rm -rf /usr/lib/python3/dist-packages/gi
    as_user "$(new_home)" ca9_capture_install
}

ca11_remove_and_purge() {
    local action kind log
    declare -A home before
    for action in remove purge; do
        for kind in with-previous standalone; do
            home[$kind]=$(new_home)
            as_user "${home[$kind]}" seed "$kind"
            before[$kind]=$(as_user "${home[$kind]}" fingerprint)
        done
        log=$(as_root apt "$action" -y metreo 2>&1)
        echo "$log"
        [ "$(grep -cF "$REMOVAL_LINE" <<<"$log")" = 1 ] || fail "$action: falta a linha do estado"
        grep -F "$REMOVAL_LINE" <<<"$log" | grep -qF 'metreo claude uninstall' ||
            fail "$action: a linha não cita o uninstall"
        as_root sh -c '! test -e /usr/bin/metreo && ! test -L /usr/bin/metreo' ||
            fail "$action: sobrou /usr/bin/metreo"
        as_root sh -c '! test -e /usr/lib/metreo' || fail "$action: sobrou /usr/lib/metreo"
        for kind in with-previous standalone; do
            as_user "${home[$kind]}" ca11_statusline_after_removal "$kind"
            [ "$(as_user "${home[$kind]}" fingerprint)" = "${before[$kind]}" ] ||
                fail "$action: o estado ou o settings.json mudou"
        done
        apt_install new --no-install-recommends
    done
}

ca1_package_version_and_source
ca2_reproducible_build
ca3_locked_dependencies
ca4_package_contents
start_container
ca10_upgrade_and_downgrade
ca5_to_ca9_on_installed_package
ca11_remove_and_purge
echo "Pacote verificado: $new_version"
