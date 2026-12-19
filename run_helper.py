import os
import shutil
import subprocess
import threading
import time
import urllib.parse
import urllib.request
import uuid

base_dir = os.path.dirname(os.path.abspath(__file__))
os.chdir(os.path.join(base_dir, "Kangaroo-256-bit"))

start_hex = "80000000000000000000000000000000000"
end_hex = "fffffffffffffffffffffffffffffffffff"
target_pubkey = "031f6a332d3c5c4f2de2378c012f429cd109ba07d69690c6c701b6bb87860d6640"

# تعداد بیت‌های DP روی 21 برای پر شدن دیرتر
dp_bits = 21
max_runtime_sec = 5 * 3600 + 45 * 60  # حاشیه ایمنی قبل از محدودیت 6 ساعته برای اجرای finally
save_interval_sec = 20 * 60
work_write_interval_sec = 300  # هماهنگ با بازه ذخیره در Release
max_release_asset_bytes = 2 * 1024 * 1024 * 1024 - 10 * 1024 * 1024  # حاشیه ایمنی زیر سقف 2GB گیت‌هاب

release_tag = "kangaroo-state"
input_file = "puzzle140.txt"
found_file = "KEYFOUNDKEYFOUND.txt"
output_file = "found_key.txt"
victory_file = "FINAL_VICTORY.txt"
work_file = "kangaroo_work.dat"
snapshot_file = "kangaroo_work_snapshot.dat"

tg_token = os.environ.get("TG_BOT_TOKEN", "").strip()
tg_chat_id = os.environ.get("TG_CHAT_ID", "").strip()
gh_token = os.environ.get("GH_TOKEN", "").strip()
gh_repo = os.environ.get("GITHUB_REPOSITORY", "").strip()


def send_telegram_message(message: str) -> bool:
    if not tg_token or not tg_chat_id:
        return False
    url = f"https://api.telegram.org/bot{tg_token}/sendMessage"
    payload = urllib.parse.urlencode({
        "chat_id": tg_chat_id,
        "text": message,
    }).encode("utf-8")
    try:
        req = urllib.request.Request(url, data=payload, method="POST")
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status == 200
    except Exception:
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

    body.extend(f"--{boundary}\r\n".encode("utf-8"))
    body.extend(b'Content-Disposition: form-data; name="chat_id"\r\n\r\n')
    body.extend(tg_chat_id.encode("utf-8"))
    body.extend(b"\r\n")

    body.extend(f"--{boundary}\r\n".encode("utf-8"))
    body.extend(b'Content-Disposition: form-data; name="caption"\r\n\r\n')
    body.extend(caption.encode("utf-8"))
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
            return resp.status == 200
    except Exception:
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


def get_remote_asset_size() -> int:
    if not gh_token or not gh_repo:
        return 0
    try:
        res = subprocess.run(
            [
                "gh",
                "api",
                f"repos/{gh_repo}/releases/tags/{release_tag}",
                "--jq",
                f'.assets[] | select(.name == "{work_file}") | .size',
            ],
            env=gh_env(),
            capture_output=True,
            text=True,
            timeout=60,
        )
        if res.returncode == 0 and res.stdout.strip().isdigit():
            return int(res.stdout.strip())
    except Exception as exc:
        print(f"Warning: could not read remote asset size: {exc}", flush=True)
    return 0


def restore_work_file() -> None:
    if not gh_token or not gh_repo:
        return
    temp_download = f"{work_file}.restore_tmp"
    try:
        secure_delete(temp_download)
        res = subprocess.run(
            ["gh", "release", "download", release_tag, "--pattern", work_file, "--output", temp_download, "--clobber"],
            env=gh_env(),
            capture_output=True,
            text=True,
            timeout=180,
        )
        if res.returncode == 0 and os.path.exists(temp_download) and os.path.getsize(temp_download) > 0:
            os.replace(temp_download, work_file)
            shutil.copy2(work_file, snapshot_file)
            print(f"Restored {work_file} ({os.path.getsize(work_file)} bytes) from release '{release_tag}'.", flush=True)
        else:
            err = (res.stderr or res.stdout or "").strip()
            if err:
                print(f"Restore skipped/failed: {err}", flush=True)
    except Exception as exc:
        print(f"Restore error: {exc}", flush=True)
    finally:
        secure_delete(temp_download)


def is_file_stable(path: str, wait_sec: float = 1.0) -> bool:
    if not os.path.exists(path):
        return False
    try:
        s1 = os.path.getsize(path)
        if s1 == 0:
            return False
        time.sleep(wait_sec)
        s2 = os.path.getsize(path)
        return s1 == s2 and s2 > 0
    except Exception:
        return False


def save_work_file_to_release() -> None:
    if not gh_token or not gh_repo:
        return
    if not is_file_stable(work_file, wait_sec=1.0):
        return

    temp_dir = "_dp_upload_tmp"
    staged_upload = f"{work_file}.upload"
    try:
        current_size = os.path.getsize(work_file)
        if current_size >= max_release_asset_bytes:
            print(
                f"Skipped upload: {work_file} ({current_size} bytes) exceeds safe GitHub Release limit.",
                flush=True,
            )
            return

        reference_size = 0
        if os.path.exists(snapshot_file) and os.path.getsize(snapshot_file) > 0:
            reference_size = os.path.getsize(snapshot_file)
        remote_size = get_remote_asset_size()
        if remote_size > reference_size:
            reference_size = remote_size

        # جلوگیری از بازنویسی فایل سالم با فایل به‌شدت کوچک‌تر یا ناقص
        if reference_size > 0 and current_size < reference_size * 0.5:
            print(
                f"Skipped upload: work_file ({current_size}) smaller than reference ({reference_size}).",
                flush=True,
            )
            return

        shutil.copy2(work_file, snapshot_file)
        shutil.copy2(snapshot_file, staged_upload)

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
            up = subprocess.run(
                [
                    "gh",
                    "release",
                    "create",
                    release_tag,
                    upload_candidate,
                    "--title",
                    "Kangaroo Saved DP State",
                    "--notes",
                    "Persistent DP work file across runs",
                ],
                env=gh_env(),
                capture_output=True,
                text=True,
                timeout=180,
            )
        else:
            up = subprocess.run(
                ["gh", "release", "upload", release_tag, upload_candidate, "--clobber"],
                env=gh_env(),
                capture_output=True,
                text=True,
                timeout=180,
            )

        if up.returncode == 0:
            print(f"Uploaded {work_file} ({current_size} bytes) to '{release_tag}'.", flush=True)
        else:
            err = (up.stderr or up.stdout or "").strip()
            print(f"Upload failed (rc={up.returncode}): {err}", flush=True)
    except Exception as exc:
        print(f"Upload error: {exc}", flush=True)
    finally:
        if os.path.isdir(temp_dir):
            shutil.rmtree(temp_dir, ignore_errors=True)
        if os.path.exists(staged_upload):
            try:
                os.remove(staged_upload)
            except Exception:
                pass


# پیام شروع کار برای اطمینان از اتصال ربات تلگرام
if send_telegram_message("کد اجرا شد و اتصال به ربات برقرار است."):
    print("Telegram startup notification sent.", flush=True)
else:
    print("Telegram startup notification failed.", flush=True)

# بازیابی DPهای ذخیره‌شده از قبل پیش از شروع جستجو
restore_work_file()

with open(input_file, "w", encoding="utf-8") as f:
    f.write(f"{start_hex}\n{end_hex}\n{target_pubkey}\n")

for old_file in [found_file, output_file]:
    secure_delete(old_file)

threads = os.cpu_count() or 2
binary_name = "./kangaroo-256" if os.path.exists("./kangaroo-256") else "./kangaroo"

cmd = [
    binary_name,
    "-t",
    str(threads),
    "-d",
    str(dp_bits),
    "-o",
    output_file,
    "-w",
    work_file,
    "-wi",
    str(work_write_interval_sec),
]
if os.path.exists(work_file) and os.path.getsize(work_file) > 0:
    cmd.extend(["-i", work_file])
cmd.append(input_file)

candidate_files = [found_file, output_file]
sent_paths = set()
last_print_time = 0.0
interval_sec = 15.0
start_time = time.time()
last_save_time = start_time
print_lock = threading.Lock()


def check_found_files() -> bool:
    found_any = False
    for path in candidate_files:
        if path in sent_paths:
            continue
        if os.path.exists(path) and os.path.getsize(path) > 0:
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read().strip()
            except Exception:
                content = ""

            if content:
                sent_paths.add(path)
                found_any = True
                print("\nپیدا شد", flush=True)

                with open(victory_file, "a", encoding="utf-8") as vf:
                    vf.write(f"\n--- {time.ctime()} [{path}] ---\n{content}\n")

                doc_ok = send_telegram_document(path, caption="پیدا شد")
                if not doc_ok:
                    send_telegram_message(f"پیدا شد\n{content}")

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


def reader_thread_func(proc: subprocess.Popen) -> None:
    global last_print_time
    if not proc.stdout:
        return
    try:
        for line in proc.stdout:
            clean_line = line.strip()
            now = time.time()
            with print_lock:
                if clean_line and (now - last_print_time >= interval_sec):
                    print(clean_line, flush=True)
                    last_print_time = now
    except Exception:
        pass


reader = threading.Thread(target=reader_thread_func, args=(process,), daemon=True)
reader.start()

try:
    while True:
        now_loop = time.time()
        if now_loop - start_time >= max_runtime_sec:
            print("\nReached safe runtime limit before timeout.", flush=True)
            break

        if now_loop - last_save_time >= save_interval_sec:
            save_work_file_to_release()
            last_save_time = time.time()

        if check_found_files():
            break

        if process.poll() is not None and not reader.is_alive():
            break

        time.sleep(2)

except KeyboardInterrupt:
    print("\nStopped.", flush=True)
finally:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
    reader.join(timeout=3)
    time.sleep(2)
    save_work_file_to_release()
    check_found_files()
    
