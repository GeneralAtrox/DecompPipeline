# The Linux side of tools/AutoOnboard/machine_setup.py (machine_setup.ps1's twin for an Ubuntu 24.04 x86-64 server): sent over ssh stdin and
# run by bash (`echo PS-UP; exec bash -s -- MODE LOGFROM MINUTES [KEY=VALUE ...]`). ASCII only, LF line ends. The same output lines as the
# Windows script: TOOL ok|missing <tool> <version>, IDLE, SPOT, HOST, PROBES, CHECK (check); STATE, LOG, LOGEND, DONE (start/status); and
# SPOT, SPOTPROC, SPOTNOTE (spot-*), INSTALL (awscli-install), DECISION (idle-dry).
# Modes: check (read-only), start (this script written to disk and run detached as the job), status, job (the install itself), grow (a
# no-op: an Ubuntu cloud image grows its root file system to the disk at boot), idle-on N | idle-off | idle-dry, spot-install |
# spot-remove | spot-status (the take-back watcher, server_agent.py under systemd), awscli-check | awscli-install.
# The tools, at the versions the Windows machines run where the result depends on them: Python 3.12 (the system's) in a venv with the kit's
# pins, Git, 7-Zip (7z), Temurin JDK 21.0.12.1+1 and Ghidra 12.1.2 (the same zip and SHA-256 as Windows) in <root>/.work/tools, clang 19
# (the judge's compiler on Linux, core/ccdriver.py), the GameCubeLoader extension and the AWS command line (snap, opt-in like on Windows). For the Xbox 360 route it also
# checks Ghidra's stock PowerPC language and OpenSSL's libcrypto (the XEX decrypt; without it a slow pure-Python one), takes 7-Zip under
# either name (7z or 7zz) and writes "xdk_kits" (<root>/kits, filled per game from the bucket by onboard_xdklib.py); for the original Xbox
# "xbox_xdk_kits" (<root>/xbox-kits, filled per game from the bucket, or with no bucket by the queue: onboard_xdksend.py), the line
# XBOX kits=N, and Ghidra's stock x86 language (optional: only the second key needs it); the retail key is
# never here: the Game Monitor sends it over ssh stdin (onboard_machinecfg.py) and the file is kept at mode 600. Downloads are checked against
# a pinned SHA-256; apt and snap check their own signatures. Root: ~/dp (venv, config.local.json, .work/tools, .work/gm = the kit checkout
# onboard_remote clones there, games/), no hand step; sudo is used only for apt, snap, systemd units and shutdown.
# Nearest existing: machine_setup.ps1 (the same modes and lines for Windows: PowerShell, WMI, scheduled tasks).
set -u
MODE="${1:-check}"; LOGFROM="${2:-0}"; MINUTES="${3:-0}"; shift 3 2>/dev/null || shift $#
NOTICE_FILE=""; NOTICE_URL=""; TAG=""
for kv in "$@"; do case "$kv" in notice_file=*) NOTICE_FILE="${kv#*=}";; notice_url=*) NOTICE_URL="${kv#*=}";; tag=*) TAG="${kv#*=}";; esac; done
ROOT="$HOME/dp"
SETUP="$ROOT/.work/setup"; TOOLS="$ROOT/.work/tools"; GAMES="$ROOT/games"; KITDIR="$ROOT/.work/gm"; VENV="$ROOT/venv"
LOG="$SETUP/install.log"; DONEF="$SETUP/done.json"; PIDF="$SETUP/job.pid"
JDK="jdk-21.0.12.1+1"; GHIDRA="ghidra_12.1.2_PUBLIC"
JDK_URL="https://github.com/adoptium/temurin21-binaries/releases/download/jdk-21.0.12.1%2B1/OpenJDK21U-jdk_x64_linux_hotspot_21.0.12.1_1.tar.gz"
JDK_SHA="ce79869e1307ed8ee1e2baa86a412b1eb5b75d10a01006d788a6f968bcfaee94"
GHIDRA_URL="https://github.com/NationalSecurityAgency/ghidra/releases/download/Ghidra_12.1.2_build/ghidra_12.1.2_PUBLIC_20260605.zip"
GHIDRA_SHA="b62e81a0390618466c019c60d8c2f796ced2509c4c1aea4a37644a77272cf99d"
GC_LOADER_URL="https://github.com/Cuyler36/Ghidra-GameCube-Loader/releases/download/1.3.1/GameCubeLoader-1.3.0-921504c-Ghidra_12.1.zip"
GC_LOADER_SHA="9892f28fc1e7f19bb3fcec7cfb4ad2ab7504503b571d93de8b142a6f7bec8ed0"
GC_EXTENSIONS="$TOOLS/$GHIDRA/Ghidra/Extensions"; GC_LOADER="$GC_EXTENSIONS/GameCubeLoader"
GC_SLEIGH="$GC_LOADER/data/languages/ppc_gekko_broadway"
PINS="numpy==2.5.4 Pillow==13.0.0 networkx==3.7 psutil==7.2.2 pycparser==3.12 zstandard==0.25.0"
APT="python3.12-venv clang-19 git unzip 7zip curl ca-certificates"
CC=/usr/bin/clang-19; SEVENZIP=$(command -v 7z 2>/dev/null || command -v 7zz 2>/dev/null || echo /usr/bin/7z)  # the 7zip package (7-Zip 23.01): 7z, on some images only 7zz
KITS="$HOME/dp/kits"; PPC_LANG='id="PowerPC:BE:64:64-32addr"'
XKITS="$HOME/dp/xbox-kits"; X86_LANG='id="x86:LE:32:default"'  # the original Xbox: its kits folder (onboard_machinecfg.NEEDS), the second key's language
SSHD_CONF=/etc/ssh/sshd_config.d/90-dp-maxstartups.conf; MAXSTART=100:30:200  # step 7
STEPS=8
AGENT_DIR="$ROOT/.work/server-agent"; SPOT_UNIT="dp-spot-watch$TAG"; IDLE_UNIT="dp-idle-stop"
SUDO="sudo -n"
#AGENT_HERE
#JOB_B64_HERE

# ---------------------------------------------------------------------------------------------- what is there
t_python() { v=$("$VENV/bin/python" -V 2>&1) && case "$v" in "Python 3.12."*) echo "${v#Python }";; esac; }
t_packages() {
    sp=$(ls -d "$VENV"/lib/python3.12/site-packages 2>/dev/null) || return 0
    for p in $PINS; do n=$(echo "${p%%==*}" | tr 'A-Z' 'a-z'); v="${p#*==}"
        ls -d "$sp"/*.dist-info 2>/dev/null | tr 'A-Z' 'a-z' | grep -q "/${n}-${v}\.dist-info$" || return 0; done
    echo "$PINS" | awk '{print $1, "and the other pins"}'
}
t_git() { git --version 2>/dev/null | awk '{print $3}'; }
t_7zip() { [ -x "$SEVENZIP" ] && "$SEVENZIP" 2>/dev/null | awk '/^7-Zip/{print $2; exit}'; }  # Ubuntu's 7zip: "7-Zip 23.01 (x64) ..."
t_jdk() { [ -x "$TOOLS/$JDK/bin/java" ] && echo "${JDK#jdk-}"; }
t_ghidra() { [ -x "$TOOLS/$GHIDRA/support/analyzeHeadless" ] && [ -x "$TOOLS/$GHIDRA/Ghidra/Features/Decompiler/os/linux_x86_64/decompile" ] && echo 12.1.2; }
t_ghidra_ppc() { grep -qs "$PPC_LANG" "$TOOLS/$GHIDRA/Ghidra/Processors/PowerPC/data/languages/ppc.ldefs" && echo PowerPC:BE:64:64-32addr; }
t_ghidra_gc() {
    grep -qs '^version=12\.1\.2$' "$GC_LOADER/extension.properties" && [ -s "$GC_LOADER/lib/GameCubeLoader.jar" ] &&
        [ -s "$GC_LOADER/lib/lz4-java-1.5.1.jar" ] && [ -s "$GC_SLEIGH.sla" ] && echo 12.1.2
}
t_ghidra_x86() { grep -qs "$X86_LANG" "$TOOLS/$GHIDRA/Ghidra/Processors/x86/data/languages/x86.ldefs" && echo x86:LE:32:default; }  # optional
t_xbox() {  # how many XDK builds the original Xbox kits folder holds (filled per game by the queue or the bucket)
    python3 -c 'import json,os,sys
try: c = json.load(open(sys.argv[1]))
except (OSError, ValueError): c = {}
k = c.get("xbox_xdk_kits") or ""
print("kits=%d" % (len(os.listdir(k)) if os.path.isdir(k) else 0))' "$ROOT/config.local.json" 2>/dev/null || echo "kits=0"
}
t_libcrypto() { python3 -c 'import ctypes.util as u; print(u.find_library("crypto") or "")' 2>/dev/null; }
t_x360() {  # never a value: whether the key is set, and how many XDK builds the kits folder holds
    python3 -c 'import json,os,sys
try: c = json.load(open(sys.argv[1]))
except (OSError, ValueError): c = {}
k = c.get("xdk_kits") or ""
print("key=%s kits=%d" % ("yes" if c.get("xex_retail_key") else "no", len(os.listdir(k)) if os.path.isdir(k) else 0))' "$ROOT/config.local.json" 2>/dev/null || echo "key=no kits=0"
}
t_clang() { [ -x "$CC" ] && "$CC" --version 2>/dev/null | awk 'NR==1{for(i=1;i<=NF;i++) if($i=="version"){print $(i+1); exit}}' | grep '^19\.'; }
t_config() {
    [ -d "$GAMES" ] && [ -d "$KITS" ] && [ -d "$XKITS" ] || return 0
    grep -qs "^MaxStartups $MAXSTART" "$SSHD_CONF" || return 0
    python3 - "$ROOT/config.local.json" "$TOOLS/$GHIDRA" "$TOOLS/$JDK" "$CC" "$SEVENZIP" "$KITS" "$XKITS" <<'PYEOF' 2>/dev/null
import json, sys
f, g, j, cc, sz, kits, xkits = sys.argv[1:8]
c = json.load(open(f))
want = {"ghidra_home": g, "java_home": j, "cc": cc, "sevenzip": sz, "xdk_kits": kits, "xbox_xdk_kits": xkits}
print("config.local.json" if all(c.get(k) == v for k, v in want.items()) else "")
PYEOF
}
t_aws() { a=$(command -v aws || ls /snap/bin/aws /usr/local/bin/aws 2>/dev/null | head -1); [ -n "$a" ] && "$a" --version 2>&1 | head -1; }
unit_on() { systemctl list-unit-files "$1" 2>/dev/null | grep -q "^$1"; }
idle_state() { f=/etc/systemd/system/$IDLE_UNIT.service; if [ -f "$f" ]; then sed -n 's/.*--minutes \([0-9]*\).*/\1/p' "$f" | head -1; else echo off; fi; }
spot_state() { unit_on "$SPOT_UNIT.service" && echo on || echo off; }

write_tests() {
    t0=$(date +%s.%N); probes=""
    for t in python:t_python python-packages:t_packages git:t_git 7-zip:t_7zip jdk:t_jdk ghidra:t_ghidra ghidra-ppc:t_ghidra_ppc ghidra-gamecube:t_ghidra_gc ghidra-x86:t_ghidra_x86 clang:t_clang libcrypto:t_libcrypto config:t_config; do
        n="${t%%:*}"; s=$(date +%s.%N); v=$(${t#*:} | head -1)
        if [ -n "$v" ]; then echo "TOOL ok $n $v"; elif [ "$n" = ghidra-x86 ]; then echo "TOOL optional $n"; else echo "TOOL missing $n"; fi
        probes="$probes $n=$(awk -v a="$s" -v b="$(date +%s.%N)" 'BEGIN{printf "%.1f", b-a}')"
    done
    echo "IDLE $(idle_state)"; echo "SPOT $(spot_state)"
    free=$(df -Pk "$HOME" | awk 'NR==2{printf "%.1f", $4/1048576}'); ram=$(awk '/MemTotal/{printf "%.1f", $2/1048576}' /proc/meminfo)
    echo "HOST free_gb=$free grow_gb=0 cores=$(nproc) ram_gb=$ram kit_dir=$KITDIR games_dir=$GAMES os=linux"
    echo "X360 $(t_x360)"
    echo "XBOX $(t_xbox)"
    echo "PROBES$probes"
    echo "CHECK seconds=$(awk -v a="$t0" -v b="$(date +%s.%N)" 'BEGIN{printf "%d", b-a}') slow="
}

# ---------------------------------------------------------------------------------------------- the job
wlog() { echo "$(date +%H:%M:%S) $*" >> "$LOG"; }
step() { wlog "step $1 of $STEPS: $2"; }
fail() { wlog "FAILED: $*"; python3 -c 'import json,sys; open(sys.argv[1],"w").write(json.dumps({"ok": False, "error": sys.argv[2]}))' "$DONEF" "$*"; exit 1; }
run() { "$@" >> "$LOG" 2>&1 || fail "$1 ${2:-} exited $?"; }
fetch() {  # url file sha256
    for i in 1 2 3; do curl -fsSL --retry 2 -o "$SETUP/$2" "$1" && break; wlog "download try $i failed"; [ $i = 3 ] && fail "download of $2 failed"; sleep 10; done
    h=$(sha256sum "$SETUP/$2" | awk '{print $1}')
    [ "$h" = "$3" ] || { rm -f "$SETUP/$2"; fail "SHA-256 of $2 is $h, not the pinned $3"; }
    wlog "sha256 ok $2"
}
install_job() {
    t0=$(date +%s)
    mkdir -p "$SETUP" "$TOOLS" "$ROOT/.work/tmp" "$GAMES" "$KITS" "$XKITS"; export TMPDIR="$ROOT/.work/tmp"
    step 1 "making the folders"
    $SUDO true 2>/dev/null || fail "sudo needs a password here: the set-up needs passwordless sudo for apt (the cloud images' default user has it)"
    step 2 "system packages (apt: $APT)"
    missing=""; for p in $APT; do dpkg-query -W -f='${Status}' "$p" 2>/dev/null | grep -q "ok installed" || missing="$missing $p"; done
    if [ -n "$missing" ]; then
        run $SUDO env DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=600 update -q
        run $SUDO env DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=600 install -y -q $missing
    else wlog "already there"; fi
    step 3 "Python 3.12 venv and packages ($PINS)"
    if [ -n "$(t_python)" ] && [ -n "$(t_packages)" ]; then wlog "already there"; else
        [ -x "$VENV/bin/python" ] || run python3.12 -m venv "$VENV"
        run "$VENV/bin/python" -m pip install --no-input --disable-pip-version-check -q $PINS
    fi
    step 4 "Java 21 (Temurin $JDK)"
    if [ -n "$(t_jdk)" ]; then wlog "already there"; else
        fetch "$JDK_URL" jdk.tar.gz "$JDK_SHA"; rm -rf "$TOOLS/_x_jdk"; mkdir -p "$TOOLS/_x_jdk"
        run tar -xzf "$SETUP/jdk.tar.gz" -C "$TOOLS/_x_jdk"; [ -d "$TOOLS/_x_jdk/$JDK" ] || fail "jdk.tar.gz holds $(ls "$TOOLS/_x_jdk"), expected $JDK"
        mv "$TOOLS/_x_jdk/$JDK" "$TOOLS/$JDK"; rm -rf "$TOOLS/_x_jdk" "$SETUP/jdk.tar.gz"
    fi
    step 5 "Ghidra 12.1.2 and GameCubeLoader"
    if [ -n "$(t_ghidra)" ]; then wlog "already there"; else
        fetch "$GHIDRA_URL" ghidra.zip "$GHIDRA_SHA"; rm -rf "$TOOLS/_x_ghidra"
        run unzip -q "$SETUP/ghidra.zip" -d "$TOOLS/_x_ghidra"; [ -d "$TOOLS/_x_ghidra/$GHIDRA" ] || fail "ghidra.zip holds $(ls "$TOOLS/_x_ghidra"), expected $GHIDRA"
        mv "$TOOLS/_x_ghidra/$GHIDRA" "$TOOLS/$GHIDRA"; rm -rf "$TOOLS/_x_ghidra" "$SETUP/ghidra.zip"
        chmod +x "$TOOLS/$GHIDRA/support/"*.sh "$TOOLS/$GHIDRA/support/analyzeHeadless" "$TOOLS/$GHIDRA/support/sleigh" "$TOOLS/$GHIDRA/ghidraRun" \
            "$TOOLS/$GHIDRA"/Ghidra/Features/Decompiler/os/linux_x86_64/* 2>>"$LOG"
    fi
    [ -n "$(t_ghidra)" ] || fail "Ghidra's analyzeHeadless or its Linux decompiler is not runnable after the unzip"
    if [ -z "$(t_ghidra_gc)" ]; then
        fetch "$GC_LOADER_URL" gamecube-loader.zip "$GC_LOADER_SHA"
        run unzip -oq "$SETUP/gamecube-loader.zip" -d "$GC_EXTENSIONS"
        # The 12.1 release has the same classes and language sources as the working 12.1.2 installation.
        run sed -i 's/^version=12\.1\r*$/version=12.1.2/' "$GC_LOADER/extension.properties"
        run env JAVA_HOME="$TOOLS/$JDK" "$TOOLS/$GHIDRA/support/sleigh" "$GC_SLEIGH.slaspec" "$GC_SLEIGH.sla"
        [ -n "$(t_ghidra_gc)" ] || fail "GameCubeLoader or its Gekko SLEIGH language is missing after installation"
        rm -f "$SETUP/gamecube-loader.zip"
    fi
    step 6 "clang 19, 7-Zip, and for Xbox 360 games Ghidra's PowerPC language and libcrypto"
    [ -n "$(t_clang)" ] || fail "clang-19 is not version 19 after apt ($($CC --version 2>&1 | head -1))"
    SEVENZIP=$(command -v 7z 2>/dev/null || command -v 7zz 2>/dev/null || echo /usr/bin/7z)
    [ -n "$(t_7zip)" ] || fail "7-Zip (7z or 7zz) is not there after apt"
    [ -n "$(t_ghidra_ppc)" ] || fail "Ghidra has no PowerPC:BE:64:64-32addr language (the Xbox 360 target needs it)"
    if [ -z "$(t_libcrypto)" ]; then  # part of every Ubuntu image (ssh needs it); asked for by either package name when it is not
        $SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y -q libssl3t64 >> "$LOG" 2>&1 || $SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y -q libssl3 >> "$LOG" 2>&1
        [ -n "$(t_libcrypto)" ] || fail "OpenSSL's libcrypto is not there after apt (libssl3t64)"
    fi
    step 7 "writing the kit's machine settings"
    run python3 - "$ROOT/config.local.json" "$TOOLS/$GHIDRA" "$TOOLS/$JDK" "$CC" "$SEVENZIP" "$KITS" "$XKITS" <<'PYEOF'
import json, os, sys
f, g, j, cc, sz, kits, xkits = sys.argv[1:8]
c = json.load(open(f)) if os.path.isfile(f) else {}
c.update({"ghidra_home": g, "java_home": j, "cc": cc, "sevenzip": sz, "xdk_kits": kits, "xbox_xdk_kits": xkits})
with os.fdopen(os.open(f + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as fh:  # mode 600: the Game Monitor adds the Xbox 360 key to this file
    fh.write(json.dumps(c, indent=2) + "\n")
os.chmod(f + ".tmp", 0o600)
os.replace(f + ".tmp", f)
PYEOF
    # sshd lets 100 connections be in their first seconds at once (default 10:30:100): a queue's 12 games starting together
    # dropped connections there with ssh exit 255 (Linux32, 2026-12-04). A reload keeps the connections that are open.
    [ "$(cat "$SSHD_CONF" 2>/dev/null)" = "MaxStartups $MAXSTART" ] || { echo "MaxStartups $MAXSTART" | $SUDO tee "$SSHD_CONF" > /dev/null &&
        { $SUDO systemctl reload ssh 2>/dev/null || $SUDO systemctl reload sshd 2>/dev/null; wlog "sshd MaxStartups $MAXSTART"; }; }
    step 8 "the take-back watcher on a Spot server, and clearing the downloads"
    tok=$(curl -s -m 2 -X PUT -H "X-aws-ec2-metadata-token-ttl-seconds: 60" http://169.254.169.254/latest/api/token)
    life=$(curl -s -m 2 -H "X-aws-ec2-metadata-token: $tok" http://169.254.169.254/latest/meta-data/instance-life-cycle)
    if [ "$life" = "spot" ]; then spot_install >> "$LOG" 2>&1; wlog "a Spot server: take-back watcher $(spot_state)"; else wlog "not a Spot server ($life): no watcher"; fi
    find "$SETUP" -maxdepth 1 -type f ! -name install.log ! -name done.json ! -name job.pid ! -name job.sh -delete
    python3 -c 'import json,sys; open(sys.argv[1],"w").write(json.dumps({"ok": True, "seconds": int(sys.argv[2]), "reboot": False, "path_changed": False}))' "$DONEF" "$(( $(date +%s) - t0 ))"
}

# ---------------------------------------------------------------------------------------------- agents (systemd, the server's own user)
unit() {  # name, description, exec, extra [Service] lines
    printf '[Unit]\nDescription=%s\nAfter=network-online.target\n\n[Service]\nUser=%s\nExecStart=%s\n%s\n' "$2" "$(id -un)" "$3" "$4" | $SUDO tee "/etc/systemd/system/$1" > /dev/null
}
spot_install() {
    write_agent
    a="/usr/bin/python3 -I $AGENT_DIR/server_agent.py watch --root $ROOT --games $GAMES"
    [ -n "$NOTICE_FILE" ] && a="$a --notice-file $NOTICE_FILE"; [ -n "$NOTICE_URL" ] && a="$a --notice-url $NOTICE_URL"
    rm -f "$ROOT/.work/spot-watch/stop-request"
    unit "$SPOT_UNIT.service" "DecompPipeline: AWS take-back watcher" "$a" "Restart=on-failure
RestartSec=60

[Install]
WantedBy=multi-user.target"
    $SUDO systemctl daemon-reload && $SUDO systemctl enable --now "$SPOT_UNIT.service" > /dev/null 2>&1
    spot_status
}
spot_remove() {
    $SUDO systemctl disable --now "$SPOT_UNIT.service" > /dev/null 2>&1; $SUDO rm -f "/etc/systemd/system/$SPOT_UNIT.service"; $SUDO systemctl daemon-reload
    rm -f "$ROOT/.work/spot-watch/watch.pid"; spot_status
}
spot_status() {
    echo "SPOT $(spot_state)"
    systemctl is-active --quiet "$SPOT_UNIT.service" && echo "SPOTPROC yes" || echo "SPOTPROC no"
    [ -f "$ROOT/.work/spot-watch/note.json" ] && echo "SPOTNOTE $(python3 -c 'import json,sys; print(json.dumps(json.load(open(sys.argv[1]))))' "$ROOT/.work/spot-watch/note.json")"
    return 0
}
idle_on() {
    write_agent
    unit "$IDLE_UNIT.service" "DecompPipeline: idle shutdown check" "/usr/bin/python3 -I $AGENT_DIR/server_agent.py idle --minutes $1 --root $ROOT --games $GAMES" "Type=oneshot
TimeoutStartSec=240"
    printf '[Unit]\nDescription=DecompPipeline: idle shutdown check every 5 minutes\n\n[Timer]\nOnBootSec=5min\nOnUnitActiveSec=5min\n\n[Install]\nWantedBy=timers.target\n' \
        | $SUDO tee "/etc/systemd/system/$IDLE_UNIT.timer" > /dev/null
    $SUDO systemctl daemon-reload && $SUDO systemctl enable --now "$IDLE_UNIT.timer" > /dev/null 2>&1
    echo "IDLE $(idle_state)"
}
idle_off() {
    $SUDO systemctl disable --now "$IDLE_UNIT.timer" > /dev/null 2>&1; $SUDO rm -f "/etc/systemd/system/$IDLE_UNIT.timer" "/etc/systemd/system/$IDLE_UNIT.service"
    $SUDO systemctl daemon-reload; rm -rf "$ROOT/.work/idle-stop"; echo "IDLE $(idle_state)"
}

job_state() {
    if [ -f "$DONEF" ]; then echo done; elif [ -f "$PIDF" ]; then kill -0 "$(cat "$PIDF")" 2>/dev/null && echo running || echo died; else echo none; fi
}

case "$MODE" in
    check) write_tests ;;
    grow) echo "GROWN free_gb=$(df -Pk "$HOME" | awk 'NR==2{printf "%.1f", $4/1048576}')" ;;
    start)
        mkdir -p "$SETUP"
        if [ "$(job_state)" = running ]; then echo "STATE running"; exit 0; fi
        rm -f "$DONEF" "$PIDF" "$LOG"
        echo "$JOB_B64" | base64 -d > "$SETUP/job.sh"
        setsid nohup bash "$SETUP/job.sh" job 0 0 < /dev/null > /dev/null 2>&1 &
        echo $! > "$PIDF"; echo "STATE started" ;;
    status)
        st=$(job_state); echo "STATE $st"
        if [ -f "$LOG" ]; then n=$(wc -l < "$LOG"); tail -n +"$((LOGFROM + 1))" "$LOG" | sed 's/^/LOG /'; echo "LOGEND $n"; fi
        [ "$st" = done ] && echo "DONE $(cat "$DONEF")" ;;
    job) install_job ;;
    idle-on) idle_on "$MINUTES" ;;
    idle-off) idle_off ;;
    idle-dry) /usr/bin/python3 -I "$AGENT_DIR/server_agent.py" idle --minutes "$MINUTES" --root "$ROOT" --games "$GAMES" --whatif ;;
    spot-install) spot_install ;;
    spot-remove) spot_remove ;;
    spot-status) spot_status ;;
    awscli-check) a=$(t_aws); if [ -n "$a" ]; then echo "TOOL ok aws-cli $a"; else echo "TOOL missing aws-cli"; fi ;;
    awscli-install)
        if [ -z "$(t_aws)" ]; then $SUDO snap install aws-cli --classic > /dev/null 2>&1 && echo "INSTALL aws-cli installed" || echo "INSTALL FAILED snap install aws-cli"; fi
        a=$(t_aws); if [ -n "$a" ]; then echo "TOOL ok aws-cli $a"; else echo "TOOL missing aws-cli"; fi ;;
esac
