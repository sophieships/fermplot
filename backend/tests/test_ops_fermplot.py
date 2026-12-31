"""Exercise the standalone lab command with a simulated Docker host."""

import shutil
from pathlib import Path

import pytest

from tests.ops_host_fixtures import OPS, run_script, stub_host

pytestmark = pytest.mark.tooling


@pytest.fixture
def lab(tmp_path: Path) -> Path:
    host = stub_host(tmp_path)
    installer = host / "deploy" / "fermplot"
    shutil.copy(OPS / "fermplot", installer)
    (host / "state" / "free-kb").write_text("12000000")
    (host / "bin" / "docker").write_text(
        r"""#!/bin/bash
set -eu
state="$HOME/../state"
case "$*" in
    version*Arch*) echo "${CPU:-linux/arm64}" ;;
    version*) echo "${ENGINE:-28.0.0}" ;;
    "compose version"*) echo "${COMPOSE:-2.35.0}" ;;
    pull*)
        if [[ -e $state/overlap ]]; then
            rm "$state/overlap"
            bash ../fermplot install > "$state/second" 2>&1 || true
        fi
        [[ ! -e "$state/offline" ]] ;;
    "image inspect"*) cat "$state/latest" ;;
    "network create"*|"network rm"*|"volume inspect"*|"network ls"*|"volume ls"*|ps*) ;;
    compose*)
        case "$*" in
            *" du -sk "*) echo "10000 data" ;;
            *" df -Pk "*) echo "volume 0 0 10000000 0% /" ;;
            *app.core.data_generation*) cat "$state/generation" ;;
            *pg_dump*)
                if [[ -f $state/signal ]]; then
                    kill -"$(cat "$state/signal")" "$(cut -d' ' -f1 ../lock/pid)"
                fi
                cat rows
                [[ ! -e "$state/dump-error" ]] ;;
            *"pg_restore --list"*) grep -qx first ;;
            *"pg_restore --exit"*) cat > rows ;;
            *"tar backend -C /app -cf"*) tar -cf - rows ;;
            *"python -c "*)
                if [[ -e $state/kill-check ]]; then kill -KILL "$(cut -d' ' -f1 ../lock/pid)"; exit 1; fi
                [[ ! -e $state/unhealthy ]] ;;
            *"up -d"*"--wait tls")
                host=$(cat tls/host)
                [[ $host != 192.0.2.99 && ! -e $state/missing ]] || exit 1
                echo "$host" > "$state/shared" ;;
            *"rm -sf tls") rm -f "$state/shared" ;;
            *"up -d"*" 240 nginx worker")
                if [[ -e $state/busy ]] && grep -q 'NGINX_HOST_PORT=8123' settings; then exit 1; fi
                [[ -f rows ]] || echo first > rows
                echo "$3" > "$state/serving"
                if [[ -e $state/kill-live ]]; then kill -KILL "$(cut -d' ' -f1 ../lock/pid)"; exit 1; fi ;;
            *" stop"*) rm -f "$state/serving" ;;
        esac ;;

    info*) echo "${RAM:-8000000000}" ;;
    run*)
        [[ ${BUSY:-0} == 0 ]] || exit 125
        echo "overlay 15000000 0 ${SPACE:-15000000} 0% /" ;;
    *) exit 2 ;;
esac
"""
    )

    shutil.copy(OPS.parents[1] / "docker/nginx/nginx.conf.template", host / "state")
    (host / "bin" / "curl").write_text(
        """#!/bin/bash
case "${!#}" in
    */api/runs) echo 401 ;;
    */nginx.conf.template) cp "$STUB_STATE/nginx.conf.template" "${!#}" ;;
    http://*|/dev/null) exit 0 ;;
    *) touch "${!#}" ;;
esac
"""
    )
    (host / "state" / "generation").write_text("4")
    (host / "state" / "latest").write_text("a" * 40)
    return host


def command(lab: Path, *args: str, **settings: str):
    return run_script(lab, lab / "deploy" / "fermplot", *args, **settings)


@pytest.mark.parametrize(
    ("setting", "value", "remedy"),
    [
        ("ENGINE", "27.5.1", "Upgrade Docker Engine"),
        ("COMPOSE", "2.9.0", "Upgrade Docker Compose"),
        ("CPU", "linux/386", "amd64 or arm64"),
        ("RAM", "2000000000", "4 GB of memory"),
        ("BUSY", "1", "port 8123 is busy"),
        ("SPACE", "500000", "on Docker's disk"),
    ],
)
def test_lab_install_explains_what_to_fix(lab: Path, setting: str, value: str, remedy: str):
    result = command(lab, "install", "8123", **{setting: value})

    assert result.returncode == 1
    assert remedy in result.stderr
    assert not list((lab / "deploy" / ".fermplot").iterdir())


def test_live_install_excludes_a_second_command_with_padded_process_times(lab: Path):
    ps = lab / "bin" / "ps"
    ps.write_text(
        "#!/bin/bash\n"
        "[[ $LC_ALL == C && $TZ == UTC ]] || exit 1\n"
        "echo '  Tue Dec  1 09:11:23 2026    '\n"
    )
    ps.chmod(0o755)
    (lab / "state" / "overlap").touch()

    result = command(lab, "install")

    assert result.returncode == 0, result.stderr
    assert "Another fermPlot command is running" in (lab / "state" / "second").read_text()


def test_new_site_refuses_an_image_that_cannot_upgrade(lab: Path):
    (lab / "state" / "generation").write_text("3")
    result = command(lab, "install")
    assert result.returncode == 1
    assert "No installable version is published yet." in result.stderr
    assert not (lab / "state" / "serving").exists()


@pytest.fixture
def installed(lab: Path) -> Path:
    result = command(lab, "install")
    assert result.returncode == 0, result.stderr
    (lab / "state" / "latest").write_text("b" * 40)
    return lab


@pytest.mark.parametrize(("signal", "code"), [("HUP", 129), ("TERM", 143)])
def test_interrupted_backup_restarts_the_site(installed: Path, signal: str, code: int):
    state = installed / "state"
    original = (state / "serving").read_text()
    (state / "signal").write_text(signal)

    result = command(installed, "backup")

    assert result.returncode == code
    assert (state / "serving").read_text() == original
    assert not list((installed / "deploy" / ".fermplot" / "backups").iterdir())


@pytest.mark.parametrize("failure", ["dump-error", "unhealthy", "kill-check", "offline"])
def test_failed_upgrade_keeps_original_site(installed: Path, failure: str):
    state = installed / "state"
    original = (state / "serving").read_text()
    (state / failure).touch()

    result = command(installed, "upgrade")

    assert result.returncode != 0
    root = installed / "deploy" / ".fermplot"
    if failure == "kill-check":
        assert not (state / "serving").exists()
        assert command(installed, "install").returncode == 0
    if failure in {"dump-error", "offline"}:
        assert not list((root / "backups").glob("*"))
    assert (state / "serving").read_text() == original
    assert [d.name for d in root.glob("lab-*")] == [original.strip()]


def test_kill_after_nginx_start_keeps_later_upload_in_next_backup(installed: Path):
    state = installed / "state"
    root = installed / "deploy" / ".fermplot"
    marker = state / "kill-live"
    marker.touch()
    assert command(installed, "upgrade").returncode != 0
    marker.unlink()
    serving = (state / "serving").read_text().strip()
    with (root / serving / "rows").open("a") as rows:
        rows.write("second\n")

    assert command(installed, "install").returncode == 0
    result = command(installed, "backup", CDPATH=".")
    assert result.returncode == 0, result.stderr
    path = Path(result.stdout.split("Backup: ")[1].splitlines()[0])
    assert (path / "database.dump").read_text() == "first\nsecond\n"


def test_damaged_backup_refused_before_creating_a_site(installed: Path):
    result = command(installed, "backup")
    assert result.returncode == 0, result.stderr
    path = Path(result.stdout.split("Backup: ")[1].splitlines()[0])
    (path / "revision").write_text("c" * 40)
    copy = installed / "empty"
    copy.mkdir()
    shutil.copy(OPS / "fermplot", copy)

    result = run_script(installed, copy / "fermplot", "restore", str(path))

    assert result.returncode == 1
    assert "damaged" in result.stderr
    assert not list((copy / ".fermplot").iterdir())


def test_retry_install_after_late_port_conflict(lab: Path):
    (lab / "state" / "busy").touch()
    assert command(lab, "install", "8123").returncode != 0
    result = command(lab, "install", "8124")
    assert result.returncode == 0, result.stderr
    assert "Open http://localhost:8124" in result.stdout


def test_shared_listener_uses_the_peer_address_and_tls(installed: Path):
    result = command(installed, "share", "lab-pc.local")
    assert result.returncode == 0, result.stderr

    [config] = (installed / "deploy" / ".fermplot").glob("lab-*/tls/nginx.conf")
    rendered = config.read_text()
    assert "listen 8443 ssl;" in rendered
    assert "set_real_ip_from" not in rendered
    assert "proxy_add_x_forwarded_for" not in rendered


def test_upgrade_keeps_the_certificate_but_restore_is_local(installed: Path):
    result = command(installed, "share", "Lab-PC.local")
    assert result.returncode == 0, result.stderr
    assert "Open https://lab-pc.local:8443" in result.stdout
    fingerprint = result.stdout.strip().split("=")[-1]

    upgrade = command(installed, "upgrade")
    assert upgrade.returncode == 0, upgrade.stderr
    assert "Open https://lab-pc.local:8443" in upgrade.stdout
    assert fingerprint in upgrade.stdout
    assert len(list((installed / "deploy" / ".fermplot").glob("lab-*/tls/key"))) == 1
    local = command(installed, "share", "off")
    assert local.returncode == 0, local.stderr
    assert "Open http://localhost:8080" in local.stdout
    path = Path(upgrade.stdout.split("Backup: ")[1].splitlines()[0])
    copy = installed / "restore"
    copy.mkdir()
    shutil.copy(OPS / "fermplot", copy)

    restored = run_script(installed, copy / "fermplot", "restore", str(path), "8125")
    assert restored.returncode == 0, restored.stderr
    assert "Open http://localhost:8125" in restored.stdout
    assert "bash fermplot share" in restored.stdout
    assert not (installed / "state" / "shared").exists()


@pytest.mark.parametrize("problem", ["expired", "missing"])
def test_unavailable_sharing_does_not_block_repeated_backups(installed: Path, problem: str):
    assert command(installed, "share", "lab-pc.local").returncode == 0
    if problem == "expired":
        openssl = installed / "bin" / "openssl"
        openssl.write_text("#!/bin/bash\nexit 1\n")
        openssl.chmod(0o755)
    else:
        (installed / "state" / "missing").touch()

    warning = "expired" if problem == "expired" else "unavailable"
    for _ in range(2):
        result = command(installed, "backup")
        assert result.returncode == 0, result.stderr
        assert "Open http://localhost:8080" in result.stdout
        assert warning in result.stderr
    assert len(list((installed / "deploy" / ".fermplot" / "backups").glob("*/database.dump"))) == 2
    assert command(installed, "admin").returncode == 0


def test_failed_address_change_restores_the_previous_listener(installed: Path):
    first = command(installed, "share", "lab-pc.local")
    assert first.returncode == 0, first.stderr
    fingerprint = first.stdout.strip().split("=")[-1]

    failed = command(installed, "share", "192.0.2.99")

    assert failed.returncode != 0
    assert (installed / "state" / "shared").read_text().strip() == "lab-pc.local"
    assert fingerprint in failed.stdout
