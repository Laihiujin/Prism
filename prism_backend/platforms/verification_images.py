"""Short-lived, request-bound verification dialog images, never browser profiles."""
import hashlib
import os
import re
import time
from pathlib import Path

MAX_IMAGE_BYTES = 2 * 1024 * 1024
IMAGE_ROOT = Path(__file__).resolve().parents[2] / 'runtime-data/verification-images'
PNG_HEADER = b'\x89PNG\r\n\x1a\n'

def image_ref(event):
    return hashlib.sha256((str(event['id'])+'\0'+str(event['timestamp'])).encode()).hexdigest()

def _path(event):
    ref = event.get('image_ref')
    if not isinstance(ref,str) or not re.fullmatch('[a-f0-9]{64}',ref) or ref != image_ref(event):
        raise ValueError('Invalid request-bound image reference')
    root = IMAGE_ROOT.resolve()
    path = (root/(ref+'.png')).resolve()
    if path.parent != root:
        raise ValueError('Image path outside verification storage')
    return path

def save_image(event, data):
    if not data.startswith(PNG_HEADER) or not 8 < len(data) <= MAX_IMAGE_BYTES:
        raise ValueError('Invalid or oversized verification PNG')
    if event.get('expires_at',0) <= time.time():
        raise ValueError('Verification request expired')
    ref = image_ref(event)
    path = _path({**event,'image_ref':ref})
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary = path.with_suffix('.'+os.urandom(6).hex()+'.tmp')
    try:
        temporary.write_bytes(data);temporary.chmod(0o600);os.replace(temporary,path)
    finally:
        if temporary.exists():temporary.unlink()
    return ref

def read_image(event):
    if event.get('expires_at',0) <= time.time():
        raise ValueError('Verification request expired')
    data = _path(event).read_bytes()
    if not data.startswith(PNG_HEADER) or not 8 < len(data) <= MAX_IMAGE_BYTES:
        raise ValueError('Invalid verification PNG')
    return data

def delete_image(event):
    if event.get('image_ref'):
        path = _path(event)
        if path.is_file():path.unlink()

def prune_expired_images(max_age=1800):
    cutoff = time.time()-max_age
    root=IMAGE_ROOT.resolve()
    if not root.is_dir():return
    for path in root.glob('*.png'):
        if re.fullmatch('[a-f0-9]{64}\.png',path.name) and not path.is_symlink() and path.stat().st_mtime < cutoff:
            if path.resolve().parent == root:path.unlink()
