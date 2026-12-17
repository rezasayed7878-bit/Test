import os
import shutil
import subprocess
import time
import urllib.parse
import urllib.request
import uuid

base_dir = os.path.dirname(os.path.abspath(__file__))
os.chdir(os.path.join(base_dir, "Kangaroo-256-bit"))

start_hex = "80000000000000000000000000000000000"
end_hex = "fffffffffffffffffffffffffffffffffff"
target_pubkey = "031f6a332d3c5c4f2de2378c012f429cd109ba07d69690c6c701b6bb87860d6640"

# تعداد بیت‌های DP روی 17 برای کاهش مصرف رم
dp_bits = 20
max_runtime_sec = 6 * 3600
save_interval_sec = 30 * 60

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

    try:
        shutil.copy2(work_file, snapshot_file)
        staged_upload = f"{work_file}.upload"
        shutil.copy2(snapshot_file, staged_upload)
        final_upload_name = work_file
        if os.path.exists(final_upload_name):
            os.remove(final_upload_name + ".bak") if os.path.exists(final_upload_name + ".bak") else None
        # آپلود مستقیم snapshot_file با نام kangaroo_work.dat از طریق تغییر نام موقت
        temp_dir = "_dp_upload_tmp"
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

        secure_delete(upload_candidate)
        secure_delete(staged_upload)
        if os.path.isdir(temp_dir):
            shutil.rmtree(temp_dir, ignore_errors=True)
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
    "600",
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
