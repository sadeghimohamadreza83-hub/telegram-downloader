import os, threading, shutil, requests
from flask import Flask
app = Flask(__name__, static_folder=None)
results = {}
def report(host, status):
    results[host] = status
    print(host, status, flush=True)

@app.get('/')
def health():
    return {'complete':len(results)==5, 'checks':results.copy()}, 200, {'Cache-Control':'no-store'}
def check():
    report('FFmpeg', bool(shutil.which('ffmpeg')))
    for host in ('api.telegram.org','www.youtube.com','www.instagram.com','www.tiktok.com'):
        try:
            with requests.get('https://'+host+'/',stream=True,allow_redirects=False,timeout=6) as r:
                report(host, 'HTTP '+str(r.status_code))
        except requests.RequestException as e:
            report(host,type(e).__name__)
threading.Thread(target=check,daemon=True).start()
if __name__=='__main__':
    app.run(host='0.0.0.0',port=int(os.getenv('PORT','8080')))
