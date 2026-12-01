"""Loopback-only nutrition tools for the dev shell.

Photo inference uses aspis/swin-finetuned-food101, converted to ONNX by onnx-community.
The model is downloaded to the user's cache and runs locally through ONNX Runtime.
"""

import hashlib
import io
import json
import math
import os
import re
import sys
from functools import lru_cache
from importlib import import_module
from pathlib import Path
from threading import Lock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

MAX_IMAGE_BYTES = 5 * 1024 * 1024
MODEL_URL = 'https://huggingface.co/onnx-community/swin-finetuned-food101-ONNX/resolve/main/onnx/model_quantized.onnx'
MODEL_SHA256 = 'a80994b195389eb16c6bfd65e55841e888bb09886e86dce0957e124ad44c64a8'
MODEL_LOCK = Lock()
CACHE = Path(os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache') / 'trainyze-nutrition'
LABELS = Path(__file__).with_name('food101_labels.txt').read_text(encoding='utf-8').splitlines()


def validate_barcode(code):
    if not re.fullmatch(r'\d{8}|\d{12,14}', code, re.ASCII):
        raise ValueError('invalid_barcode')
    return code


def _nutrient(value):
    return value if type(value) in (float, int) and math.isfinite(value) and value >= 0 else None


@lru_cache(maxsize=128)
def lookup_product(code):
    validate_barcode(code)
    url = f'https://world.openfoodfacts.org/api/v2/product/{code}?fields=product_name,product_name_sv,brands,nutriments'
    request = Request(url, headers={'User-Agent': 'Trainyze Nutrition Preview/0.1 (https://trainyze.com)'})
    try:
        with urlopen(request, timeout=7) as reply:
            product = json.load(reply).get('product') or {}
    except HTTPError as exc:
        if exc.code == 404:
            return None
        raise
    name = product.get('product_name_sv') or product.get('product_name')
    if not name:
        return None
    n = product.get('nutriments') or {}
    return {
        'name': name[:120], 'brand': (product.get('brands') or '')[:80],
        'kcal': _nutrient(n.get('energy-kcal_100g')),
        'protein': _nutrient(n.get('proteins_100g')),
        'carbs': _nutrient(n.get('carbohydrates_100g')),
        'fat': _nutrient(n.get('fat_100g')),
        'source': 'barcode',
    }


def _preview_dependency(name):
    dependencies = str(CACHE / 'python')
    if dependencies not in sys.path:
        sys.path.append(dependencies)
    return import_module(name)


def _read_image(data):
    Image = _preview_dependency('PIL.Image')
    ImageOps = _preview_dependency('PIL.ImageOps')

    try:
        with Image.open(io.BytesIO(data)) as original:
            if original.width * original.height > 20_000_000:
                raise ValueError('invalid_image')
            image = ImageOps.exif_transpose(original).convert('RGB')
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError('invalid_image') from exc
    return image


def scan_barcode(data):
    zxingcpp = _preview_dependency('zxingcpp')
    for result in zxingcpp.read_barcodes(_read_image(data), formats=zxingcpp.BarcodeFormat.AllRetail):
        try:
            return validate_barcode(result.text)
        except ValueError:
            continue
    return None


@lru_cache(maxsize=1)
def _load_model():
    ort = _preview_dependency('onnxruntime')
    CACHE.mkdir(parents=True, exist_ok=True)
    file = CACHE / 'swin-food101-int8.onnx'
    if not file.exists() or hashlib.sha256(file.read_bytes()).hexdigest() != MODEL_SHA256:
        with urlopen(MODEL_URL, timeout=20) as response:
            data = response.read(100 * 1024 * 1024)
        if hashlib.sha256(data).hexdigest() != MODEL_SHA256:
            raise OSError('Model checksum mismatch')
        file.write_bytes(data)
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    return ort.InferenceSession(str(file), sess_options=options, providers=['CPUExecutionProvider'])


def recognize_food(data):
    np = _preview_dependency('numpy')
    Image = _preview_dependency('PIL.Image')

    image = _read_image(data).resize((224, 224), Image.Resampling.BICUBIC)
    pixels = np.asarray(image, dtype=np.float32) / 255
    pixels = (pixels - np.array([.485, .456, .406], dtype=np.float32)) / np.array([.229, .224, .225], dtype=np.float32)
    tensor = np.ascontiguousarray(pixels.transpose(2, 0, 1)[None])
    with MODEL_LOCK:
        model = _load_model()
        logits = model.run(None, {model.get_inputs()[0].name: tensor})[0].ravel()
    top = np.argsort(logits)[-3:][::-1]
    return [LABELS[index] for index in top]
