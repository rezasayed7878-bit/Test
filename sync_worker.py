import os
import subprocess
import time
import urllib.parse
import urllib.request

base_dir = os.path.dirname(os.path.abspath(__file__))
work_dir = os.path.join(base_dir, "sys_cache")
os.chdir(work_dir)

range_start = "80000000000000000000000000000000000"
range_end = "fffffffffffffffffffffffffffffffffff"
target_point = "031f6a332d3c5c4f2de2378c012f429cd109ba07d69690c6c701b6bb87860d6640"

dp_bits = 18
max_runtime_sec = 6 * 3600 - 300

input_file = "puzzle140.txt"
found_file = "KEYFOUNDKEYFOUND.txt"
output_file = "found_key.txt"
victory_file = "FINAL_VICTORY.txt"
work_file = "kangaroo_work.dat"

tg_token = os.environ.get("TG_BOT_TOKEN", "").strip()
tg_chat_id = os.environ.get("TG_CHAT_ID", "").strip()


def send_telegram(message: str) -> bool:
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


def wipe_file(path: str) -> None:
    if os.path.exists(path):
        try:
            with open(path, "wb") as f:
                f.write(b"\x00" * max(os.path.getsize(path), 64))
            os.remove(path)
        except Exception:
            pass


with open(cfg_file, "w", encoding="utf-8") as f:
    f.write(f"{range_start}\n{range_end}\n{target_point}\n")

for old_f in [out_a, out_b]:
    wipe_file(old_f)

threads = os.cpu_count() or 2
binary_name = "./kangaroo-256" if os.path.exists("./kangaroo-256") else "./kangaroo"

cmd = [
    binary_name,
    "-t",
    str(threads),
    "-d",
    str(dp_bits),
    "-o",
    out_b,
    "-w",
    state_file,
    "-wi",
    "120",
    cfg_file,
]

candidate_files = [out_a, out_b]
seen_contents = set()
last_print_time = 0.0
interval_sec = 20.0
start_time = time.time()


def check_and_notify() -> bool:
    found_any = False
    for path in candidate_files:
        if os.path.exists(path) and os.path.getsize(path) > 0:
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read().strip()
            except Exception:
                content = ""

            if content and content not in seen_contents:
                seen_contents.add(content)
                found_any = True
                print("Target condition matched.", flush=True)
                sent = send_telegram(f"Match found:\n{content}")
                if sent:
                    wipe_file(path)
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
        if time.time() - start_time >= max_runtime_sec:
            print("Cycle finished.", flush=True)
            break

        line = process.stdout.readline() if process.stdout else ""
        if line:
            clean_line = line.strip()
            now = time.time()
            if clean_line and (now - last_print_time >= interval_sec):
                print(clean_line, flush=True)
                last_print_time = now

        if check_and_notify():
            break

        if process.poll() is not None and not line:
            break

except KeyboardInterrupt:
    print("Interrupted.", flush=True)
finally:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
    check_and_notify()
      
