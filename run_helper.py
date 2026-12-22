import glob
import hashlib
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

base_dir = os.path.dirname(os.path.abspath(__file__))
repo_dir = os.path.join(base_dir, "Kangaroo-256")
if not os.path.isdir(repo_dir):
    repo_dir = base_dir
os.chdir(repo_dir)

start_hex = "80000000000000000000000000000000000"
end_hex = "fffffffffffffffffffffffffffffffffff"
target_pubkey = "031f6a332d3c5c4f2de2378c012f429cd109ba07d69690c6c701b6bb87860d6640"

dp_bits = 21
max_runtime_sec = 6 * 3600
save_interval_sec = 3 * 60

release_tag = "kangaroo-state"
input_file = "puzzle140.txt"
output_prefix = "kangaroo_out"
victory_file = "FINAL_VICTORY.txt"
work_file = "kangaroo_work.dat"
snapshot_file = "kangaroo_work_snapshot.dat"

tg_token = os.environ.get("TG_BOT_TOKEN", "").strip()
tg_chat_id = os.environ.get("TG_CHAT_ID", "").strip()
gh_token = os.environ.get("GH_TOKEN", "").strip()
gh_repo = os.environ.get("GITHUB_REPOSITORY", "").strip()

SECP256K1_P = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F


def normalize_pubkeys(pubkey_hex: str) -> list[str]:
    clean = pubkey_hex.strip().lower().removeprefix("0x")
    variants: list[str] = []

    def add(val: str) -> None:
        if val not in variants:
            variants.append(val)

    add(clean)

    if len(clean) == 66 and clean[:2] in ("02", "03"):
        x = int(clean[2:], 16)
        need_odd = clean[:2] == "03"
        y_sq = (pow(x, 3, SECP256K1_P) + 7) % SECP256K1_P
        y = pow(y_sq, (SECP256K1_P + 1) // 4, SECP256K1_P)
        if (y % 2 == 1) != need_odd:
            y = SECP256K1_P - y
        add(f"04{x:064x}{y:064x}")
    elif len(clean) == 130 and clean[:2] == "04":
        x_hex = clean[2:66]
        y = int(clean[66:], 16)
        prefix = "03" if (y % 2 == 1) else "02"
        add(f"{prefix}{x_hex}")

    return variants


def send_telegram_message(message: str) -> bool:
    if not tg_token or not tg_chat_id:
        print("TG error: TG_BOT_TOKEN or TG_CHAT_ID is empty.", flush=True)
        return False
    url = f"https://api.telegram.org/bot{tg_token}/sendMessage"
    payload = urllib.parse.urlencode({
        "chat_id": tg_chat_id,
        "text": message,
    }).encode("utf-8")
    try:
        req = urllib.request.Request(url, data=payload, method="POST")
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            if resp.status == 200 and '"ok":true' in body.replace(" ", ""):
                return True
            print(f"TG response error ({resp.status}): {body}", flush=True)
            return False
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        print(f"TG HTTP error {e.code}: {err_body}", flush=True)
        return False
    except Exception as e:
        print(f"TG error: {e}", flush=True)
        return False


def send_telegram_document(file_path: str, caption: str = "پیدا شد") -> bool:
    if not tg_token or not tg_chat_id or not os.path.exists(file_path):
        return False
    url = f"https://api.telegram.org/bot{tg_token}/sendDocument"
    boundary = f"----WebKitFormBoundary{uuid.uuid4().hex}"
    filename = os.path.basename(file_path)

    with open(file_path, "rb") as f:
        file_bytes = f.read()

    body = bytearray()
    for field, val in [("chat_id", tg_chat_id), ("caption", caption)]:
        body.extend(f"--{boundary}\r\n".encode("utf-8"))
        body.extend(f'Content-Disposition: form-data; name="{field}"\r\n\r\n'.encode("utf-8"))
        body.extend(val.encode("utf-8"))
        body.extend(b"\r\n")

    body.extend(f"--{boundary}\r\n".encode("utf-8"))
    body.extend(
        f'Content-Disposition: form-data; name="document"; filename="{filename}"\r\n'.encode("utf-8")
    )
    body.extend(b"Content-Type: application/octet-stream\r\n\r\n")
    body.extend(file_bytes)
    body.extend(b"\r\n")
    body.extend(f"--{boundary}--\r\n".encode("utf-8"))

    headers = {
        "Content-Type": f"multipart/form-data; boundary={boundary}",
        "Content-Length": str(len(body)),
    }
    try:
        req = urllib.request.Request(url, data=bytes(body), headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=30) as resp:
            res_text = resp.read().decode("utf-8", errors="replace")
            if resp.status == 200 and '"ok":true' in res_text.replace(" ", ""):
                return True
            print(f"TG doc response error ({resp.status}): {res_text}", flush=True)
            return False
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        print(f"TG doc HTTP error {e.code}: {err_body}", flush=True)
        return False
    except Exception as e:
        print(f"TG doc error: {e}", flush=True)
        return False


def secure_delete(path: str) -> None:
    if os.path.exists(path):
        try:
            size = os.path.getsize(path)
            with open(path, "wb") as f:
                f.write(b"\x00" * max(size, 64))
            os.remove(path)
        except Exception:
            pass


def gh_env() -> dict:
    env = os.environ.copy()
    if gh_token:
        env["GH_TOKEN"] = gh_token
    if gh_repo:
        env["GH_REPO"] = gh_repo
    return env


def restore_work_file() -> None:
    if not gh_token or not gh_repo:
        return
    try:
        res = subprocess.run(
            ["gh", "release", "download", release_tag, "--pattern", work_file, "--output", work_file, "--clobber"],
            env=gh_env(),
            capture_output=True,
            text=True,
            timeout=120,
        )
        if res.returncode == 0 and os.path.exists(work_file) and os.path.getsize(work_file) > 0:
            print(f"Restored {work_file} from release '{release_tag}'.", flush=True)
    except Exception:
        pass


def save_work_file_to_release() -> None:
    if not gh_token or not gh_repo:
        return
    if not os.path.exists(work_file) or os.path.getsize(work_file) == 0:
        return

    temp_dir = "_dp_upload_tmp"
    try:
        shutil.copy2(work_file, snapshot_file)
        os.makedirs(temp_dir, exist_ok=True)
        upload_candidate = os.path.join(temp_dir, work_file)
        shutil.copy2(snapshot_file, upload_candidate)

        check = subprocess.run(
            ["gh", "release", "view", release_tag],
            env=gh_env(),
            capture_output=True,
            text=True,
            timeout=60,
        )
        if check.returncode != 0:
            subprocess.run(
                [
                    "gh", "release", "create", release_tag, upload_candidate,
                    "--title", "Kangaroo Saved DP State",
                    "--notes", "Persistent DP work file across runs",
                ],
                env=gh_env(),
                capture_output=True,
                text=True,
                timeout=120,
            )
        else:
            subprocess.run(
                ["gh", "release", "upload", release_tag, upload_candidate, "--clobber"],
                env=gh_env(),
                capture_output=True,
                text=True,
                timeout=120,
            )
    except Exception:
        pass
    finally:
        if os.path.isdir(temp_dir):
            shutil.rmtree(temp_dir, ignore_errors=True)


def find_binary() -> str:
    for candidate in ["./kangaroo", "./Kangaroo", "./kangaroo-256"]:
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    raise FileNotFoundError("Kangaroo binary not found after build.")


def discover_output_files() -> list[str]:
    patterns = [
        f"{output_prefix}*",
        "KEYFOUND*.txt",
        "found*.txt",
    ]
    ignored = {input_file, work_file, snapshot_file, victory_file}
    found_paths: list[str] = []
    seen = set()

    for pat in patterns:
        for path in sorted(glob.glob(pat)):
            if not os.path.isfile(path):
                continue
            if os.path.basename(path) in ignored:
                continue
            if path.endswith((".dat", ".work", ".tmp", ".bak")):
                continue
            if path not in seen:
                seen.add(path)
                found_paths.append(path)
    return found_paths


if send_telegram_message("کد اجرا شد و اتصال به ربات برقرار است."):
    print("Telegram startup notification sent.", flush=True)
else:
    print("Telegram startup notification failed.", flush=True)

restore_work_file()

pubkey_variants = normalize_pubkeys(target_pubkey)
with open(input_file, "w", encoding="utf-8") as f:
    f.write(f"{start_hex}\n{end_hex}\n")
    for pk in pubkey_variants:
        f.write(f"{pk}\n")

for old_file in discover_output_files():
    secure_delete(old_file)

threads = os.cpu_count() or 2
binary_name = find_binary()

cmd = [
    binary_name,
    "-t", str(threads),
    "-d", str(dp_bits),
    "-o", output_prefix,
    "-ws",
    "-w", work_file,
    "-wi", "120",
]
if os.path.exists(work_file) and os.path.getsize(work_file) > 0:
    cmd.extend(["-i", work_file])
cmd.append(input_file)

sent_digests = set()
stdout_hit_reported = False
last_print_time = 0.0
interval_sec = 15.0
start_time = time.time()
last_save_time = start_time


def check_found_files() -> bool:
    found_any = False
    for path in discover_output_files():
        if os.path.getsize(path) == 0:
            continue
        try:
            with open(path, "rb") as f:
                raw = f.read()
        except Exception:
            continue

        content = raw.decode("utf-8", errors="replace").strip()
        if not content:
            continue

        digest = hashlib.sha256(raw).hexdigest()
        if digest in sent_digests:
            continue

        sent_digests.add(digest)
        found_any = True
        print(f"\nپیدا شد ({path})", flush=True)

        with open(victory_file, "a", encoding="utf-8") as vf:
            vf.write(f"\n--- {time.ctime()} [{path}] ---\n{content}\n")

        doc_ok = send_telegram_document(path, caption=f"پیدا شد ({path})")
        if not doc_ok:
            send_telegram_message(f"پیدا شد ({path})\n{content}")

        secure_delete(path)
        secure_delete(victory_file)
    return found_any


process = subprocess.Popen(
    cmd,
    stdout=subprocess.PIPE,
    stderr=subprocess.STDOUT,
    text=True,
    bufsize=1,
)

try:
    while True:
        now_loop = time.time()
        if now_loop - start_time >= max_runtime_sec:
            print("\nReached 6-hour runtime limit.", flush=True)
            break

        if now_loop - last_save_time >= save_interval_sec:
            save_work_file_to_release()
            last_save_time = time.time()

        line = process.stdout.readline() if process.stdout else ""
        if line:
            clean_line = line.strip()
            if (not stdout_hit_reported) and any(k in clean_line for k in ("Priv:", "KEYFOUND", "[1S]")):
                stdout_hit_reported = True
                send_telegram_message(f"پیدا شد (stdout)\n{clean_line}")
            now = time.time()
            if clean_line and (now - last_print_time >= interval_sec):
                print(clean_line, flush=True)
                last_print_time = now

        if check_found_files():
            break

        if process.poll() is not None and not line:
            break

except KeyboardInterrupt:
    print("\nStopped.", flush=True)
finally:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
    save_work_file_to_release()
    secure_delete(snapshot_file)
    check_found_files()
    
