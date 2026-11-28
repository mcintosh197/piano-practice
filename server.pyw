# Serves the Piano Project folder at http://localhost:8777 so Chrome lets the app use the piano (MIDI),
# and runs the recording-to-MIDI converter (convert.py) for the app's Converter tab.
# Started by "Start Piano Practice.bat". Runs with pythonw (no window), so there is nowhere to print
# request logs or errors - send them to nowhere instead of crashing on every request.
import functools
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from urllib.parse import parse_qs, urlparse

sys.stdout = sys.stderr = open(os.devnull, 'w')

root = os.path.dirname(os.path.abspath(__file__))
SONGS = os.path.join(root, 'songs')
WORK = os.path.join(root, 'converter-work')
CONVERTER_PY = os.path.join(root, 'converter-env', 'Scripts', 'python.exe')
PORT = 8777
ALLOWED_HOSTS = {f'localhost:{PORT}', f'127.0.0.1:{PORT}'}
AUDIO_TYPES = {'.mp3', '.wav', '.flac', '.ogg'}
MAX_UPLOAD = 300 * 1024 * 1024
MAX_MIDI = 5 * 1024 * 1024

jobs = {}                          # id -> {'state', 'progress', 'error', 'notes', 'dir', 'name'}
convert_lock = threading.Lock()    # one conversion at a time - each one uses the whole CPU


def safe_name(name):
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', '', name).strip().strip('.')
    return name[:120] or 'Untitled'


def run_job(job_id, src):
    job = jobs[job_id]
    with convert_lock:
        job['state'] = 'working'
        out = os.path.join(job['dir'], 'result.mid')    # convert.py also writes notes.json beside it
        proc = subprocess.Popen([CONVERTER_PY, os.path.join(root, 'convert.py'), src, job['dir']],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        error = None
        for line in proc.stdout:
            if line.startswith('PROGRESS '):
                job['progress'] = int(line.split()[1])
            elif line.startswith('NOTES '):
                job['notes'] = [int(x) for x in line.split()[1:3]]
            elif line.startswith('ERROR '):
                error = line[6:].strip()
        proc.wait()
        if proc.returncode == 0 and os.path.exists(out):
            job['state'] = 'done'
        else:
            job['state'] = 'error'
            job['error'] = error or 'The converter stopped unexpectedly.'


def clean_old_work():
    if not os.path.isdir(WORK):
        return
    for d in os.listdir(WORK):
        p = os.path.join(WORK, d)
        if time.time() - os.path.getmtime(p) > 24 * 3600:
            shutil.rmtree(p, ignore_errors=True)


class Handler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self):
        # Make Chrome re-check the page on every load, so app updates show up without a hard refresh
        if urlparse(self.path).path.endswith('.html'):
            self.send_header('Cache-Control', 'no-cache')
        super().end_headers()

    def send_json(self, obj, status=200):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def from_our_page(self):
        # Websites open in other tabs can also send requests to localhost; only accept the app's own page
        if self.headers.get('Host') not in ALLOWED_HOSTS:
            return False
        origin = self.headers.get('Origin')
        return origin is None if self.command == 'GET' else origin in {f'http://{h}' for h in ALLOWED_HOSTS}

    def do_GET(self):
        if self.headers.get('Host') not in ALLOWED_HOSTS:
            return self.send_error(403)
        m = re.fullmatch(r'/api/convert/([0-9a-f]{32})(?:/(result\.mid|notes\.json))?', urlparse(self.path).path)
        if not m:
            return super().do_GET()
        job = jobs.get(m.group(1))
        if not job:
            return self.send_json({'error': 'Unknown job'}, 404)
        if not m.group(2):
            return self.send_json({k: job.get(k) for k in ('state', 'progress', 'error', 'notes', 'name')})
        path = os.path.join(job['dir'], m.group(2))
        if job['state'] != 'done' or not os.path.exists(path):
            return self.send_error(404)
        data = open(path, 'rb').read()
        self.send_response(200)
        self.send_header('Content-Type', 'audio/midi' if path.endswith('.mid') else 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        if not self.from_our_page():
            return self.send_error(403)
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path == '/api/convert':
            return self.start_convert(q.get('name', 'recording'))
        if url.path == '/api/save':
            return self.save(q)
        self.send_error(404)

    def start_convert(self, filename):
        ext = os.path.splitext(filename)[1].lower()
        if ext not in AUDIO_TYPES:
            return self.send_json({'error': 'Please use an MP3, WAV, FLAC or OGG file.'}, 400)
        length = int(self.headers.get('Content-Length') or 0)
        if not 0 < length <= MAX_UPLOAD:
            return self.send_json({'error': 'That file is empty or too big (over 300 MB).'}, 400)
        if not os.path.exists(CONVERTER_PY):
            return self.send_json({'error': 'The converter is not installed (converter-env is missing).'}, 500)
        job_id = uuid.uuid4().hex
        job_dir = os.path.join(WORK, job_id)
        os.makedirs(job_dir)
        src = os.path.join(job_dir, 'input' + ext)
        with open(src, 'wb') as f:
            left = length
            while left:
                chunk = self.rfile.read(min(left, 1 << 20))
                if not chunk:
                    break
                f.write(chunk)
                left -= len(chunk)
        jobs[job_id] = {'state': 'queued', 'progress': 0, 'error': None, 'notes': None,
                        'dir': job_dir, 'name': os.path.splitext(filename)[0]}
        threading.Thread(target=run_job, args=(job_id, src), daemon=True).start()
        self.send_json({'id': job_id})

    def save(self, q):
        job = jobs.get(q.get('job', ''))
        if not job or job['state'] != 'done':
            return self.send_json({'error': 'Nothing to save yet.'}, 400)
        name = safe_name(q.get('name', job['name'])) + '.mid'
        dest = os.path.join(SONGS, name)
        if os.path.exists(dest) and q.get('overwrite') != '1':
            return self.send_json({'error': 'exists', 'file': name}, 409)
        os.makedirs(SONGS, exist_ok=True)
        # the app sends the song as cleaned up with its slider; without a body, save the converter's own result
        length = int(self.headers.get('Content-Length') or 0)
        if length:
            data = self.rfile.read(min(length, MAX_MIDI))
            if length > MAX_MIDI or not data.startswith(b'MThd'):
                return self.send_json({'error': 'That is not a MIDI file.'}, 400)
            with open(dest, 'wb') as f:
                f.write(data)
        else:
            shutil.copyfile(os.path.join(job['dir'], 'result.mid'), dest)
        self.send_json({'file': name})


clean_old_work()
handler = functools.partial(Handler, directory=root)
# Without this, Windows lets a second copy share the port instead of failing, so launches would pile up
http.server.ThreadingHTTPServer.allow_reuse_address = False
try:
    server = http.server.ThreadingHTTPServer(('127.0.0.1', PORT), handler)
except OSError:
    sys.exit(0)   # already running from an earlier launch
server.serve_forever()
