"""Regenerate the single-file, network-free desk with pinned scripts."""
from pathlib import Path
from hashlib import sha256
from base64 import b64encode
import argparse, re

HERE = Path(__file__).resolve().parent

def render():
    scripts, hashes = [], []
    for file in ('engine.js','example.js','ui.js'):
        text = (HERE / file).read_text(encoding='utf-8')
        if '</script' in text.lower():
            raise ValueError(file)
        hashes.append("'sha256-" + b64encode(sha256(text.encode()).digest()).decode() + "'")
        scripts.append('<script>' + text + '</script>')
    html = (HERE / 'frame.html').read_text(encoding='utf-8')
    html = html.replace('@@SCRIPTS@@',' '.join(hashes))
    html = html.replace('@@ICON@@',b64encode((HERE / 'mark.svg').read_bytes()).decode())
    html = html.replace('@@LOGO@@',(HERE / 'mark.svg').read_text().strip())
    html = html.replace('@@JS@@','\n'.join(scripts))
    if re.search(r'@@\w+@@',html):
        raise ValueError('unfilled slot')
    return html.encode()

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--check', action='store_true')
    dest = HERE / 'index.html'
    if parser.parse_args().check:
        if dest.read_bytes() != render():
            raise SystemExit('Run python3 scan/build.py')
        print('Single-file scanner matches sources')
    else:
        dest.write_bytes(render())
