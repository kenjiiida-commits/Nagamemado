#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ながめ窓 (Nagamemado) - Ubuntu用 写真閲覧ソフト
  ・フォルダツリー＋サムネイル一覧
  ・大きく表示（拡大縮小・回転・全画面）
  ・撮影情報（EXIF）の表示
  ・スライドショー
  ・ファイル操作（ゴミ箱へ・名前変更・コピー・移動）

Copyright (c) 2026 飯田顕治
License: MIT
"""

import os
import re
import math
import time
import hashlib
import threading
import urllib.parse
import json
import sqlite3
import sys
import shutil
import subprocess
import datetime
from collections import OrderedDict

from PySide6.QtCore import (
    Qt, QObject, QRunnable, QThreadPool, Signal, QSize, QSettings, QTimer,
    QDir, QFile, QStandardPaths, QUrl, QRectF, QRect, QPoint,
    QPropertyAnimation, QEasingCurve, QEvent, QPointF, QSizeF, QProcess,
)
from PySide6.QtGui import (
    QImageReader, QImage, QPixmap, QIcon, QStandardItemModel, QStandardItem,
    QAction, QKeySequence, QPainter, QColor, QDesktopServices, QImageIOHandler,
    QFont, QPen, QBrush, QPainterPath, QMovie,
)
from PySide6.QtNetwork import (
    QNetworkAccessManager, QNetworkRequest, QNetworkReply, QNetworkDiskCache,
)
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QSplitter, QTreeView, QListView,
    QFileSystemModel, QToolBar, QLineEdit, QComboBox, QSlider, QLabel,
    QDockWidget, QTextBrowser, QVBoxLayout, QHBoxLayout, QGraphicsView,
    QGraphicsScene, QGraphicsPixmapItem, QMessageBox, QInputDialog,
    QFileDialog, QAbstractItemView, QStyle, QToolButton, QFrame, QSizePolicy,
    QCheckBox, QStyledItemDelegate, QMenu, QDialog, QRadioButton, QDialogButtonBox,
    QPushButton, QProgressBar, QScrollArea, QListWidget, QListWidgetItem, QGroupBox,
    QProgressDialog,
)

try:   # 動画の再生（python3-pyside6.qtmultimedia が無くても他は動く）
    from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
    from PySide6.QtMultimediaWidgets import QGraphicsVideoItem
    HAS_MM = True
except Exception:
    HAS_MM = False

try:
    from PIL import Image
    HAS_PIL = True
except Exception:  # Pillow が無くても動くようにする
    HAS_PIL = False

APP_NAME = "ながめ窓"
APP_ID = "nagamemado"
VERSION = "0.9.0"

PATH_ROLE = Qt.UserRole + 1
SIZE_ROLE = Qt.UserRole + 2
MTIME_ROLE = Qt.UserRole + 3
THUMB_ROLE = Qt.UserRole + 4   # 読み込み済みサムネイルの大きさ
HEADER_ROLE = Qt.UserRole + 5  # 「2026年10月」などの区切り見出し

# 大きな写真（1億画素など）も開けるように、読み込み上限を広げる（MB）
QImageReader.setAllocationLimit(2048)


# ----------------------------------------------------------------------
# 小さな便利関数
# ----------------------------------------------------------------------
def supported_exts():
    """このパソコンのQtで読める画像の拡張子"""
    fmts = {bytes(f).decode().lower() for f in QImageReader.supportedImageFormats()}
    wanted = {"jpg", "jpeg", "jpe", "png", "gif", "bmp", "webp", "tif", "tiff",
              "heic", "heif", "avif", "jxl", "ico", "tga", "pbm", "pgm", "ppm",
              "xbm", "xpm", "svg", "jfif"}
    exts = fmts & wanted
    if "jpeg" in exts or "jpg" in exts:
        exts |= {"jpg", "jpeg", "jpe", "jfif"}
    if "tiff" in exts or "tif" in exts:
        exts |= {"tif", "tiff"}
    return {"." + e for e in exts}


IMAGE_EXTS = set()


def is_image(name):
    return os.path.splitext(name)[1].lower() in IMAGE_EXTS


# ----------------------------------------------------------------------
# 動画（スマホで撮った MP4 など）
# ----------------------------------------------------------------------
VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".3gp", ".webm", ".mkv", ".avi"}
FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
_VIDEO_META = {}


def is_video(name):
    return os.path.splitext(name)[1].lower() in VIDEO_EXTS


def is_media(name):
    return is_image(name) or is_video(name)


def video_meta(path):
    """動画の情報 {duration, width, height, taken, lat, lon} を ffprobe で読む（覚えておく）"""
    try:
        mtime = os.stat(path).st_mtime
    except OSError:
        return {}
    key = (path, mtime)
    if key in _VIDEO_META:
        return _VIDEO_META[key]
    meta = {}
    if FFPROBE:
        try:
            r = subprocess.run([FFPROBE, "-v", "error", "-print_format", "json",
                                "-show_format", "-show_streams", path],
                               capture_output=True, timeout=20)
            info = json.loads(r.stdout.decode("utf-8", "ignore") or "{}")
        except Exception:
            info = {}
        fmt = info.get("format", {})
        tags = {k.lower(): v for k, v in (fmt.get("tags") or {}).items()}
        try:
            meta["duration"] = float(fmt.get("duration", 0))
        except ValueError:
            pass
        for st in info.get("streams", []):
            if st.get("codec_type") == "video":
                w, h = st.get("width"), st.get("height")
                rot = 0
                try:
                    rot = int(float((st.get("tags") or {}).get("rotate", 0)))
                except ValueError:
                    pass
                for sd in st.get("side_data_list", []) or []:
                    if "rotation" in sd:
                        try:
                            rot = int(float(sd["rotation"]))
                        except ValueError:
                            pass
                if w and h:
                    if abs(rot) % 180 == 90:
                        w, h = h, w
                    meta["width"], meta["height"] = w, h
                break
        # 撮影日時（iPhone はその土地の時刻、Android は世界標準時で入っている）
        ct = tags.get("com.apple.quicktime.creationdate") or tags.get("creation_time") or ""
        if ct:
            try:
                d = datetime.datetime.fromisoformat(ct.replace("Z", "+00:00"))
                if d.tzinfo is not None:
                    d = d.astimezone()
                if d.year > 1971:
                    meta["taken"] = d.strftime("%Y:%m:%d %H:%M:%S")
            except ValueError:
                pass
        loc = tags.get("com.apple.quicktime.location.iso6709") or tags.get("location") or ""
        m = re.match(r"^([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)", loc)
        if m:
            lat, lon = float(m.group(1)), float(m.group(2))
            if -90 <= lat <= 90 and -180 <= lon <= 180 and (abs(lat) > 1e-6 or abs(lon) > 1e-6):
                meta["lat"], meta["lon"] = lat, lon
    _VIDEO_META[key] = meta
    return meta


def video_frame(path, size):
    """動画の1コマを取り出して QImage にする（ffmpeg を使う）"""
    if not FFMPEG:
        return QImage()
    dur = video_meta(path).get("duration") or 0
    for t in ([min(1.0, dur * 0.1)] if dur else []) + [0]:
        try:
            r = subprocess.run(
                [FFMPEG, "-v", "error", "-ss", f"{t:.2f}", "-i", path, "-frames:v", "1",
                 "-vf", f"scale={size}:{size}:force_original_aspect_ratio=decrease",
                 "-f", "image2pipe", "-vcodec", "png", "-"],
                capture_output=True, timeout=30)
            img = QImage.fromData(r.stdout, "PNG")
            if not img.isNull():
                return img
        except Exception:
            pass
    return QImage()


def fmt_duration(sec):
    sec = int(round(sec or 0))
    h, rest = divmod(sec, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def human_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0
    return f"{n:.1f} GB"


def natural_key(s):
    """ IMG_2.jpg が IMG_10.jpg より前に来る並べ方 """
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def unique_path(folder, name):
    """同じ名前があれば「名前 (1).jpg」のようにずらす"""
    base, ext = os.path.splitext(name)
    cand = os.path.join(folder, name)
    i = 1
    while os.path.exists(cand):
        cand = os.path.join(folder, f"{base} ({i}){ext}")
        i += 1
    return cand


def move_to_trash(path):
    """ゴミ箱へ移動（失敗したら gio trash を試す）"""
    try:
        res = QFile.moveToTrash(path)
        ok = res[0] if isinstance(res, tuple) else bool(res)
        if ok:
            return True
    except Exception:
        pass
    try:
        r = subprocess.run(["gio", "trash", path], capture_output=True)
        return r.returncode == 0
    except Exception:
        return False


def theme_icon(names, fallback):
    for n in names:
        ic = QIcon.fromTheme(n)
        if not ic.isNull():
            return ic
    return QApplication.style().standardIcon(fallback)


def load_image(path):
    reader = QImageReader(path)
    reader.setAutoTransform(True)   # EXIFの向きに合わせて自動回転
    img = reader.read()
    return img, reader.errorString()


# ----------------------------------------------------------------------
# サムネイルの保存（Ubuntu標準の ~/.cache/thumbnails を使う。「ファイル」アプリと共有）
# ----------------------------------------------------------------------
THUMB_ROOT = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"),
                          "thumbnails")
THUMB_CACHE_ON = True
_THUMB_DIRS = ("normal", "large", "x-large", "xx-large")


def file_uri(path):
    return "file://" + urllib.parse.quote(os.path.abspath(path), safe="/!$&'()*+,;=:@")


def thumb_cache_path(path, bucket_dir):
    h = hashlib.md5(file_uri(path).encode("utf-8")).hexdigest()
    return os.path.join(THUMB_ROOT, bucket_dir, h + ".png")


def forget_thumbnails(path):
    """保存してあるサムネイルを消す（回転したときなど）"""
    for d in _THUMB_DIRS:
        try:
            os.remove(thumb_cache_path(path, d))
        except OSError:
            pass


def _fit(img, size):
    if not img.isNull() and (img.width() > size or img.height() > size):
        return img.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    return img


def make_thumbnail(path, size):
    """サムネイルを返す。保存済みがあれば使い、無ければ作って保存する"""
    bucket, bdir = (256, "large") if size <= 256 else (512, "x-large")
    try:
        st = os.stat(path)
    except OSError:
        return QImage()
    use_cache = THUMB_CACHE_ON and not os.path.abspath(path).startswith(THUMB_ROOT + os.sep)
    uri = file_uri(path)
    mtime = str(int(st.st_mtime))
    fn = thumb_cache_path(path, bdir)
    if use_cache and os.path.exists(fn):
        img = QImage(fn)
        if not img.isNull() and img.text("Thumb::MTime") == mtime and img.text("Thumb::URI") == uri:
            return _fit(img, size)
    if is_video(path):
        img = video_frame(path, bucket)
    else:
        reader = QImageReader(path)
        reader.setAutoTransform(True)
        sz = reader.size()
        if sz.isValid() and (sz.width() > bucket or sz.height() > bucket):
            reader.setScaledSize(sz.scaled(bucket, bucket, Qt.KeepAspectRatio))
        img = _fit(reader.read(), bucket)
    if img.isNull():
        return img
    if use_cache:
        try:
            os.makedirs(os.path.dirname(fn), mode=0o700, exist_ok=True)
            out = img.convertToFormat(QImage.Format_ARGB32) if img.hasAlphaChannel() else img
            out.setText("Thumb::URI", uri)
            out.setText("Thumb::MTime", mtime)
            out.setText("Thumb::Size", str(st.st_size))
            out.setText("Software", f"Nagamemado {VERSION}")
            tmp = f"{fn}.{os.getpid()}.{threading.get_ident()}.tmp"
            if out.save(tmp, "PNG"):
                os.chmod(tmp, 0o600)
                os.replace(tmp, fn)
        except OSError:
            pass
    return _fit(img, size)


# ----------------------------------------------------------------------
# 回転して保存
# ----------------------------------------------------------------------
JPEG_EXTS = {".jpg", ".jpeg", ".jpe", ".jfif"}
PIL_SAVE = {".png": "PNG", ".bmp": "BMP", ".tif": "TIFF", ".tiff": "TIFF", ".webp": "WEBP"}
_ROT_CW = {1: 6, 6: 3, 3: 8, 8: 1}
_ROT_CCW = {1: 8, 8: 3, 3: 6, 6: 1}


def can_rotate_save(path):
    ext = os.path.splitext(path)[1].lower()
    return ext in JPEG_EXTS or (HAS_PIL and ext in PIL_SAVE)


def _jpeg_find_orientation(data):
    """JPEGの中の「向き」情報の場所を探す。
    戻り値: ("tag", 位置, バイト順, 今の値) / ("noexif", SOIの後の挿入位置) / ("other",)"""
    if data[:2] != b"\xff\xd8":
        return ("bad",)
    i, insert_at = 2, 2
    while i + 4 <= len(data):
        if data[i] != 0xFF:
            return ("bad",)
        marker = data[i + 1]
        if marker in (0xD9, 0xDA):
            break
        seglen = int.from_bytes(data[i + 2:i + 4], "big")
        if marker == 0xE0:
            insert_at = i + 2 + seglen     # JFIF の後ろに入れる
        if marker == 0xE1 and data[i + 4:i + 10] == b"Exif\x00\x00":
            t = i + 10
            bo = {b"II": "little", b"MM": "big"}.get(bytes(data[t:t + 2]))
            if bo is None:
                return ("other",)
            ifd0 = t + int.from_bytes(data[t + 4:t + 8], bo)
            n = int.from_bytes(data[ifd0:ifd0 + 2], bo)
            for k in range(n):
                e = ifd0 + 2 + 12 * k
                if int.from_bytes(data[e:e + 2], bo) == 0x0112:
                    if int.from_bytes(data[e + 2:e + 4], bo) != 3:
                        return ("exifnotag", i, i + 2 + seglen)
                    return ("tag", e + 8, bo, int.from_bytes(data[e + 8:e + 10], bo))
            return ("exifnotag", i, i + 2 + seglen)
        i += 2 + seglen
    return ("noexif", insert_at)


def _exif_orientation_segment(value):
    tiff = (b"MM\x00\x2a\x00\x00\x00\x08" + (1).to_bytes(2, "big") +
            (0x0112).to_bytes(2, "big") + (3).to_bytes(2, "big") + (1).to_bytes(4, "big") +
            value.to_bytes(2, "big") + b"\x00\x00" + (0).to_bytes(4, "big"))
    payload = b"Exif\x00\x00" + tiff
    return b"\xff\xe1" + (len(payload) + 2).to_bytes(2, "big") + payload


def _write_atomic(path, data, mode):
    tmp = f"{path}.nagamemado.tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def rotate_and_save(path, cw=True):
    """写真を90度回転して保存する。戻り値 (成功したか, 説明)"""
    ext = os.path.splitext(path)[1].lower()
    try:
        st = os.stat(path)
    except OSError as e:
        return False, str(e)
    how = ""
    try:
        done = False
        if ext in JPEG_EXTS:
            with open(path, "rb") as f:
                data = bytearray(f.read())
            found = _jpeg_find_orientation(data)
            table = _ROT_CW if cw else _ROT_CCW
            if found[0] == "tag" and found[3] in table:
                pos, bo = found[1], found[2]
                data[pos:pos + 2] = table[found[3]].to_bytes(2, bo)
                _write_atomic(path, bytes(data), st.st_mode & 0o7777)
                done, how = True, "画質はそのまま（向きの情報だけ変更）"
            elif found[0] == "noexif":
                at = found[1]
                data[at:at] = _exif_orientation_segment(table[1])
                _write_atomic(path, bytes(data), st.st_mode & 0o7777)
                done, how = True, "画質はそのまま（向きの情報を追加）"
            elif found[0] == "exifnotag" and HAS_PIL:
                # EXIF はあるが向きの情報が無い：EXIF の部分だけ作り直す（写真の中身はそのまま）
                a, b = found[1], found[2]
                ex = Image.Exif()
                ex.load(bytes(data[a + 10:b]))
                for ifd in (0x8769, 0x8825, 0xA005):
                    try:
                        ex.get_ifd(ifd)
                    except Exception:
                        pass
                cur = ex.get(0x0112, 1)
                if cur in table:
                    ex[0x0112] = table[cur]
                    payload = ex.tobytes()
                    if not payload.startswith(b"Exif\x00\x00"):
                        payload = b"Exif\x00\x00" + payload
                    if len(payload) + 2 <= 0xFFFF:
                        seg = b"\xff\xe1" + (len(payload) + 2).to_bytes(2, "big") + payload
                        data[a:b] = seg
                        _write_atomic(path, bytes(data), st.st_mode & 0o7777)
                        done, how = True, "画質はそのまま（向きの情報を追加）"
        if not done:
            if not HAS_PIL or (ext not in JPEG_EXTS and ext not in PIL_SAVE):
                return False, "この形式の写真は回転して保存できません"
            from PIL import ImageOps
            with Image.open(path) as im:
                if getattr(im, "n_frames", 1) > 1:
                    return False, "動く画像は回転して保存できません"
                im.load()
                icc = im.info.get("icc_profile")
                exif = im.getexif()
                fmt = "JPEG" if ext in JPEG_EXTS else PIL_SAVE[ext]
                out = ImageOps.exif_transpose(im)
                out = out.transpose(Image.Transpose.ROTATE_270 if cw else Image.Transpose.ROTATE_90)
            exif[0x0112] = 1
            kw = {"exif": exif.tobytes()}
            if icc:
                kw["icc_profile"] = icc
            if fmt == "JPEG":
                kw.update(quality=95, subsampling=0)
                if out.mode not in ("RGB", "L", "CMYK"):
                    out = out.convert("RGB")
                how = "高画質で保存し直しました"
            elif fmt == "WEBP":
                kw.update(quality=95)
                how = "高画質で保存し直しました"
            else:
                how = "画質はそのまま（保存し直し）"
            tmp = f"{path}.nagamemado.tmp"
            out.save(tmp, fmt, **kw)
            os.chmod(tmp, st.st_mode & 0o7777)
            os.replace(tmp, path)
    except Exception as e:
        try:
            os.remove(f"{path}.nagamemado.tmp")
        except OSError:
            pass
        return False, f"保存できませんでした：{e}"
    try:
        os.utime(path, (st.st_atime, st.st_mtime))   # 更新日時は元のまま
    except OSError:
        pass
    forget_thumbnails(path)
    return True, how


# ----------------------------------------------------------------------
# 撮影情報（EXIF）
# ----------------------------------------------------------------------
FLASH_TEXT = {0: "発光なし", 1: "発光", 5: "発光（反射光なし）", 7: "発光（反射光あり）",
              9: "強制発光", 16: "発光禁止", 24: "自動・発光なし", 25: "自動・発光"}
WB_TEXT = {0: "自動", 1: "マニュアル"}


def _num(v):
    try:
        return float(v)
    except Exception:
        try:
            return v[0] / v[1]
        except Exception:
            return None


def _clean(v):
    if isinstance(v, bytes):
        try:
            v = v.decode("utf-8", "ignore")
        except Exception:
            return ""
    return str(v).replace("\x00", "").strip()


def _dms_to_deg(dms, ref):
    try:
        d, m, s = (_num(x) for x in dms)
        deg = d + m / 60.0 + s / 3600.0
        if _clean(ref) in ("S", "W"):
            deg = -deg
        return deg
    except Exception:
        return None


HEIF_EXTS = {".heic", ".heif", ".hif", ".avif"}


def _iso_boxes(data, start, end):
    """HEIC（ISOBMFF形式）の箱を順に取り出す"""
    i = start
    while i + 8 <= end:
        size = int.from_bytes(data[i:i + 4], "big")
        typ = bytes(data[i + 4:i + 8])
        hdr = 8
        if size == 1:
            size = int.from_bytes(data[i + 8:i + 16], "big")
            hdr = 16
        elif size == 0:
            size = end - i
        if size < hdr or i + size > end:
            break
        yield typ, i + hdr, i + size
        i += size


def heif_exif_bytes(path):
    """HEIC ファイルの中から EXIF（TIFF形式）の部分を取り出す。無ければ None"""
    with open(path, "rb") as f:
        head = f.read(4 * 1024 * 1024)
        meta = None
        for typ, st, en in _iso_boxes(head, 0, len(head)):
            if typ == b"meta":
                meta = (st + 4, en)
                break
        if meta is None:
            return None
        exif_id, locs = None, {}
        for typ, st, en in _iso_boxes(head, *meta):
            if typ == b"iinf":
                ver = head[st]
                q = st + 4 + (2 if ver == 0 else 4)
                for t2, s2, _e2 in _iso_boxes(head, q, en):
                    if t2 != b"infe" or head[s2] < 2:
                        continue
                    v, r = head[s2], s2 + 4
                    if v == 2:
                        iid = int.from_bytes(head[r:r + 2], "big")
                        r += 2
                    else:
                        iid = int.from_bytes(head[r:r + 4], "big")
                        r += 4
                    r += 2   # item_protection_index
                    if head[r:r + 4] == b"Exif":
                        exif_id = iid
            elif typ == b"iloc":
                ver = head[st]
                pos = [st + 4]

                def rd(n):
                    v = int.from_bytes(head[pos[0]:pos[0] + n], "big") if n else 0
                    pos[0] += n
                    return v
                b1, b2 = rd(1), rd(1)
                off_sz, len_sz, base_sz = b1 >> 4, b1 & 15, b2 >> 4
                idx_sz = (b2 & 15) if ver in (1, 2) else 0
                count = rd(2) if ver < 2 else rd(4)
                for _ in range(count):
                    iid = rd(2) if ver < 2 else rd(4)
                    method = rd(2) & 15 if ver in (1, 2) else 0
                    rd(2)    # data_reference_index
                    base = rd(base_sz)
                    exts = []
                    for _ in range(rd(2)):
                        rd(idx_sz)
                        exts.append((base + rd(off_sz), rd(len_sz)))
                    locs[iid] = (method, exts)
        if exif_id is None or exif_id not in locs or locs[exif_id][0] != 0:
            return None
        buf = b""
        for off, ln in locs[exif_id][1]:
            f.seek(off)
            buf += f.read(ln)
    if len(buf) < 8:
        return None
    skip = int.from_bytes(buf[0:4], "big")
    tiff = buf[4 + skip:]
    return tiff if tiff[:2] in (b"II", b"MM") else None


def get_exif(path):
    """EXIF を {"base": 基本, "exif": 撮影情報, "gps": 位置情報} の辞書で返す。無ければ None"""
    if not HAS_PIL:
        return None
    try:
        if os.path.splitext(path)[1].lower() in HEIF_EXTS:
            raw = heif_exif_bytes(path)
            if not raw:
                return None
            ex = Image.Exif()
            ex.load(raw)
        else:
            im = Image.open(path)
            try:
                ex = im.getexif()
            except Exception:
                im.close()
                return None
            out = _exif_dict(ex)
            im.close()
            return out
        return _exif_dict(ex)
    except Exception:
        return None


def _exif_dict(ex):
    if not ex:
        return None
    base = dict(ex)
    try:
        sub = dict(ex.get_ifd(0x8769))
    except Exception:
        sub = {}
    try:
        gps = dict(ex.get_ifd(0x8825))
    except Exception:
        gps = {}
    return {"base": base, "exif": sub, "gps": gps}


# ----------------------------------------------------------------------
# 撮影日時・位置情報・地名を覚えておく（~/.cache/nagamemado/meta.sqlite）
#   大きなフォルダでも、2回目からは写真を読み直さずにすむ
# ----------------------------------------------------------------------
class MetaCache:
    def __init__(self):
        base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
        self.file = os.path.join(base, "nagamemado", "meta.sqlite")
        self.lock = threading.Lock()
        self.mem, self.dirty = {}, set()
        self.places, self.dirty_places = {}, set()
        self.db = None
        try:
            os.makedirs(os.path.dirname(self.file), exist_ok=True)
            self.db = sqlite3.connect(self.file, check_same_thread=False, timeout=5)
            self.db.execute("CREATE TABLE IF NOT EXISTS meta(path TEXT PRIMARY KEY, mtime REAL, "
                            "size INTEGER, taken TEXT, gps TEXT)")
            self.db.execute("CREATE TABLE IF NOT EXISTS place(key TEXT PRIMARY KEY, name TEXT)")
            for path, mtime, size, taken, gps in self.db.execute(
                    "SELECT path, mtime, size, taken, gps FROM meta"):
                self.mem[path] = {"mtime": mtime, "size": size, "taken": taken, "gps": gps}
            for key, name in self.db.execute("SELECT key, name FROM place"):
                self.places[key] = name
        except Exception:
            self.db = None

    def get(self, path, st):
        e = self.mem.get(path)
        if e and e["mtime"] == st.st_mtime and e["size"] == st.st_size:
            return e
        return None

    def put(self, path, st, **kw):
        with self.lock:
            e = self.mem.get(path)
            if not e or e["mtime"] != st.st_mtime or e["size"] != st.st_size:
                e = {"mtime": st.st_mtime, "size": st.st_size, "taken": None, "gps": None}
            e.update(kw)
            self.mem[path] = e
            self.dirty.add(path)

    @staticmethod
    def place_key(lat, lon):
        return f"{lat:.4f},{lon:.4f}"

    def get_place(self, lat, lon):
        return self.places.get(self.place_key(lat, lon))

    def put_place(self, lat, lon, name):
        with self.lock:
            k = self.place_key(lat, lon)
            self.places[k] = name
            self.dirty_places.add(k)

    def flush(self):
        if self.db is None:
            return
        with self.lock:
            rows = [(p, self.mem[p]["mtime"], self.mem[p]["size"], self.mem[p]["taken"], self.mem[p]["gps"])
                    for p in self.dirty if p in self.mem]
            prow = [(k, self.places[k]) for k in self.dirty_places]
            self.dirty.clear()
            self.dirty_places.clear()
            if not rows and not prow:
                return
            try:
                self.db.executemany("INSERT OR REPLACE INTO meta VALUES (?, ?, ?, ?, ?)", rows)
                self.db.executemany("INSERT OR REPLACE INTO place VALUES (?, ?)", prow)
                self.db.commit()
            except Exception:
                pass


META = None   # 起動時に作る


def read_taken(path):
    """撮影日時 'YYYY:MM:DD HH:MM:SS'（無ければ空文字）。覚えていればそれを使う"""
    try:
        st = os.stat(path)
    except OSError:
        return ""
    e = META.get(path, st) if META else None
    if e and e["taken"] is not None:
        return e["taken"]
    t = _read_taken_raw(path)
    if META:
        META.put(path, st, taken=t)
    return t


def _read_taken_raw(path):
    if is_video(path):
        return video_meta(path).get("taken", "")
    d = get_exif(path)
    if not d:
        return ""
    dt = _clean(d["exif"].get(36867) or d["base"].get(306) or "")
    return dt if re.match(r"^\d{4}:\d{2}:\d{2}", dt) else ""


def read_exif(path):
    """(見出し, 値) のリストと、GPS座標（あれば）を返す"""
    rows, gps_pos = [], None
    if is_video(path):
        m = video_meta(path)
        if m.get("taken"):
            try:
                txt = datetime.datetime.strptime(m["taken"], "%Y:%m:%d %H:%M:%S").strftime(
                    "%Y年%m月%d日 %H:%M:%S")
            except ValueError:
                txt = m["taken"]
            rows.append(("撮影日時", txt))
        if "lat" in m:
            gps_pos = (m["lat"], m["lon"])
            rows.append(("撮影場所", f"{m['lat']:.6f}, {m['lon']:.6f}"))
        return rows, gps_pos
    d = get_exif(path)
    if not d:
        return rows, gps_pos
    base, sub, gps = d["base"], d["exif"], d["gps"]

    def g(tag):
        return sub.get(tag, base.get(tag))

    dt = g(36867) or g(306)
    if dt:
        s = _clean(dt)
        try:
            d = datetime.datetime.strptime(s, "%Y:%m:%d %H:%M:%S")
            s = d.strftime("%Y年%m月%d日 %H:%M:%S")
        except Exception:
            pass
        rows.append(("撮影日時", s))

    make, model = _clean(g(271) or ""), _clean(g(272) or "")
    if model:
        cam = model if (not make or model.lower().startswith(make.lower().split()[0])) \
            else f"{make} {model}"
        rows.append(("カメラ", cam))
    elif make:
        rows.append(("カメラ", make))

    lens = _clean(g(42036) or "")
    if lens:
        rows.append(("レンズ", lens))

    exp = _num(g(33434)) if g(33434) is not None else None
    if exp:
        if exp < 1:
            rows.append(("シャッター速度", f"1/{round(1 / exp)} 秒"))
        else:
            rows.append(("シャッター速度", f"{exp:g} 秒"))

    fn = _num(g(33437)) if g(33437) is not None else None
    if fn:
        rows.append(("絞り", f"F{fn:.1f}"))

    iso = g(34855)
    if iso:
        if isinstance(iso, (tuple, list)):
            iso = iso[0]
        rows.append(("ISO感度", f"ISO {iso}"))

    fl = _num(g(37386)) if g(37386) is not None else None
    if fl:
        f35 = g(41989)
        txt = f"{fl:g} mm"
        if f35:
            txt += f"（35mm換算 {f35} mm）"
        rows.append(("焦点距離", txt))

    eb = _num(g(37380)) if g(37380) is not None else None
    if eb is not None and abs(eb) > 0.001:
        rows.append(("露出補正", f"{eb:+.1f} EV"))

    fl_v = g(37385)
    if fl_v is not None:
        try:
            rows.append(("フラッシュ", FLASH_TEXT.get(int(fl_v), "発光" if int(fl_v) & 1 else "発光なし")))
        except Exception:
            pass

    wb = g(41987)
    if wb is not None:
        try:
            rows.append(("ホワイトバランス", WB_TEXT.get(int(wb), str(wb))))
        except Exception:
            pass

    sw = _clean(g(305) or "")
    if sw:
        rows.append(("ソフトウェア", sw))

    if gps and 2 in gps and 4 in gps:
        lat = _dms_to_deg(gps[2], gps.get(1, "N"))
        lon = _dms_to_deg(gps[4], gps.get(3, "E"))
        if lat is not None and lon is not None:
            gps_pos = (lat, lon)
            rows.append(("撮影場所", f"{lat:.6f}, {lon:.6f}"))

    return rows, gps_pos


def basic_info(path):
    rows = []
    try:
        st = os.stat(path)
    except OSError:
        return rows
    rows.append(("ファイル名", os.path.basename(path)))
    rows.append(("場所", os.path.dirname(path)))
    rows.append(("ファイルサイズ", f"{human_size(st.st_size)}（{st.st_size:,} バイト）"))
    if is_video(path):
        m = video_meta(path)
        rows.append(("種類", "動画"))
        if m.get("duration"):
            rows.append(("長さ", fmt_duration(m["duration"])))
        if m.get("width"):
            rows.append(("画面の大きさ", f"{m['width']} × {m['height']}"))
        if not FFPROBE:
            rows.append(("お知らせ", "動画の詳しい情報を見るには ffmpeg を入れてください"))
        mt = datetime.datetime.fromtimestamp(st.st_mtime)
        rows.append(("更新日時", mt.strftime("%Y年%m月%d日 %H:%M:%S")))
        return rows
    reader = QImageReader(path)
    sz = reader.size()
    if sz.isValid():
        w, h = sz.width(), sz.height()
        try:
            if reader.transformation() & QImageIOHandler.Transformation.TransformationRotate90:
                w, h = h, w
        except Exception:
            pass
        mp = w * h / 1_000_000
        rows.append(("画素数", f"{w} × {h}（{mp:.1f} メガピクセル）"))
    fmt = bytes(reader.format()).decode().upper()
    if fmt:
        rows.append(("形式", fmt))
    mt = datetime.datetime.fromtimestamp(st.st_mtime)
    rows.append(("更新日時", mt.strftime("%Y年%m月%d日 %H:%M:%S")))
    return rows


def info_html(path, place=None):
    """place：地名（None＝まだ分からない／調べている、""＝地名なし）"""
    if not path:
        return "<p style='color:gray'>写真を選ぶと、ここに情報が出ます。</p>"
    esc = lambda s: (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
    out = ["<style>td{padding:2px 6px;vertical-align:top} td.k{color:#777;white-space:nowrap}"
           " h4{margin:6px 0 2px 0}</style>"]
    out.append("<h4>ファイル</h4><table>")
    for k, v in basic_info(path):
        out.append(f"<tr><td class='k'>{esc(k)}</td><td>{esc(v)}</td></tr>")
    out.append("</table>")
    rows, pos = read_exif(path)
    out.append("<h4>撮影情報</h4>")
    if rows:
        out.append("<table>")
        for k, v in rows:
            out.append(f"<tr><td class='k'>{esc(k)}</td><td>{esc(v)}</td></tr>")
            if k == "撮影場所" and pos:
                if place:
                    out.append(f"<tr><td class='k'>地名</td><td><b>{esc(place)}</b></td></tr>")
                elif place is None:
                    out.append("<tr><td class='k'>地名</td><td style='color:gray'>調べています…</td></tr>")
        out.append("</table>")
        if pos:
            lat, lon = pos
            url = f"https://maps.gsi.go.jp/#16/{lat:.6f}/{lon:.6f}/"
            out.append(f"<p><a href='{url}'>地理院地図で撮影場所を見る</a></p>")
    elif not HAS_PIL:
        out.append("<p style='color:gray'>撮影情報を読むには python3-pil が必要です。</p>")
    else:
        out.append("<p style='color:gray'>撮影情報はありません。</p>")
    return "".join(out)


# ----------------------------------------------------------------------
# お気に入り（★）：~/.local/share/nagamemado/favorites.json に保存
# ----------------------------------------------------------------------
class Favorites:
    def __init__(self):
        base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
        self.file = os.path.join(base, "nagamemado", "favorites.json")
        self.paths = set()
        try:
            with open(self.file, encoding="utf-8") as f:
                self.paths = set(json.load(f))
        except Exception:
            pass

    def has(self, p):
        return p in self.paths

    def set(self, paths, on):
        for p in paths:
            if on:
                self.paths.add(p)
            else:
                self.paths.discard(p)
        self.save()

    def rename(self, old, new):
        if old in self.paths:
            self.paths.discard(old)
            self.paths.add(new)
            self.save()

    def remove(self, p):
        if p in self.paths:
            self.paths.discard(p)
            self.save()

    def save(self):
        try:
            os.makedirs(os.path.dirname(self.file), exist_ok=True)
            tmp = self.file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(sorted(self.paths), f, ensure_ascii=False, indent=0)
            os.replace(tmp, self.file)
        except OSError:
            pass


FAV = None   # 起動時に作る


# ----------------------------------------------------------------------
# 位置情報を消して書き出す
# ----------------------------------------------------------------------
_XMP_SIGS = (b"http://ns.adobe.com/xap/1.0/\x00", b"http://ns.adobe.com/xmp/extension/\x00")


def _exif_without_gps(raw_tiff):
    """EXIF（TIFF形式）から位置情報だけを取り除いたものを返す"""
    ex = Image.Exif()
    ex.load(raw_tiff)
    for ifd in (0x8769, 0xA005):
        try:
            ex.get_ifd(ifd)
        except Exception:
            pass
    if 0x8825 in ex:
        del ex[0x8825]
    out = ex.tobytes()
    return out if out.startswith(b"Exif\x00\x00") else b"Exif\x00\x00" + out


def _clean_jpeg_bytes(data, mode):
    """JPEGの写真の中身はそのままで、情報の部分だけ取り除く。mode: 'gps' か 'all'"""
    if data[:2] != b"\xff\xd8":
        raise ValueError("JPEGではありません")
    out = bytearray(b"\xff\xd8")
    i, orientation = 2, None
    while i + 4 <= len(data):
        if data[i] != 0xFF:
            raise ValueError("JPEGの形が正しくありません")
        marker = data[i + 1]
        if marker == 0xDA:          # ここから先は写真の中身
            break
        seglen = int.from_bytes(data[i + 2:i + 4], "big")
        seg = data[i:i + 2 + seglen]
        body = seg[4:]
        keep = True
        if marker == 0xE1 and body.startswith(b"Exif\x00\x00"):
            try:
                ex = Image.Exif()
                ex.load(bytes(body[6:]))
                orientation = ex.get(0x0112)
            except Exception:
                pass
            if mode == "gps":
                payload = _exif_without_gps(bytes(body[6:]))
                if len(payload) + 2 > 0xFFFF:
                    raise ValueError("撮影情報が大きすぎます")
                seg = b"\xff\xe1" + (len(payload) + 2).to_bytes(2, "big") + payload
            else:
                keep = False
        elif marker == 0xE1 and body.startswith(_XMP_SIGS):
            keep = False            # XMP にも位置情報が入ることがあるので消す
        elif marker == 0xED and mode == "all":
            keep = False            # IPTC など
        elif marker == 0xFE and mode == "all":
            keep = False            # コメント
        if keep:
            out += seg
        i += 2 + seglen
    if mode == "all" and orientation and orientation != 1:
        out[2:2] = _exif_orientation_segment(orientation)   # 向きだけは残す
    out += data[i:]
    return bytes(out)


def export_clean(src, dest, mode="gps", max_side=0):
    """位置情報（mode='gps'）や撮影情報すべて（mode='all'）を消したコピーを dest に書く。
    戻り値 (成功したか, 実際に書いたパス, 説明)"""
    ext = os.path.splitext(src)[1].lower()
    if ext in VIDEO_EXTS:
        return False, dest, "動画は書き出せません"
    try:
        if ext in HEIF_EXTS:
            return False, dest, "HEIC はまだ書き出せません"
        if max_side:
            if not HAS_PIL:
                return False, dest, "縮小には python3-pil が必要です"
            from PIL import ImageOps
            with Image.open(src) as im:
                if getattr(im, "n_frames", 1) > 1:
                    return False, dest, "動く画像は縮小できません"
                im.load()
                icc = im.info.get("icc_profile")
                ex = im.getexif()
                out = ImageOps.exif_transpose(im)
            if max(out.size) > max_side:
                out.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            fmt = {".png": "PNG", ".webp": "WEBP"}.get(ext, "JPEG")
            if fmt == "JPEG" and ext not in JPEG_EXTS:
                dest = os.path.splitext(dest)[0] + ".jpg"
            kw = {}
            if icc:
                kw["icc_profile"] = icc
            if mode == "gps" and ex:
                for ifd in (0x8769, 0xA005):
                    try:
                        ex.get_ifd(ifd)
                    except Exception:
                        pass
                if 0x8825 in ex:
                    del ex[0x8825]
                ex[0x0112] = 1
                kw["exif"] = ex.tobytes()
            if fmt == "JPEG":
                if out.mode not in ("RGB", "L"):
                    out = out.convert("RGB")
                kw.update(quality=90)
            elif fmt == "WEBP":
                kw.update(quality=90)
            out.save(dest, fmt, **kw)
            how = "縮小して書き出し"
        elif ext in JPEG_EXTS:
            with open(src, "rb") as f:
                data = f.read()
            with open(dest, "wb") as f:
                f.write(_clean_jpeg_bytes(data, mode))
            how = "画質はそのまま"
        elif HAS_PIL and ext in (".png", ".webp", ".tif", ".tiff"):
            with Image.open(src) as im:
                if getattr(im, "n_frames", 1) > 1:
                    if not im.getexif():
                        shutil.copyfile(src, dest)
                        return True, dest, "そのままコピー"
                    return False, dest, "動く画像は書き出せません"
                im.load()
                icc = im.info.get("icc_profile")
                ex = im.getexif()
                fmt = PIL_SAVE[ext]
                if not ex:
                    shutil.copyfile(src, dest)
                    return True, dest, "そのままコピー（もともと情報なし）"
                kw = {}
                if icc:
                    kw["icc_profile"] = icc
                if mode == "gps":
                    for ifd in (0x8769, 0xA005):
                        try:
                            ex.get_ifd(ifd)
                        except Exception:
                            pass
                    if 0x8825 in ex:
                        del ex[0x8825]
                    kw["exif"] = ex.tobytes()
                if fmt == "WEBP":
                    kw.update(lossless=True)
                im.save(dest, fmt, **kw)
            how = "画質はそのまま"
        else:
            shutil.copyfile(src, dest)      # GIF・BMP などはもともと位置情報を持たない
            how = "そのままコピー"
    except Exception as e:
        try:
            os.remove(dest)
        except OSError:
            pass
        return False, dest, f"書き出せませんでした：{e}"
    if _read_gps_raw(dest) is not None:     # 念のため、書き出したファイルそのものを確かめる
        try:
            os.remove(dest)
        except OSError:
            pass
        return False, dest, "位置情報を消しきれなかったので書き出しをやめました"
    return True, dest, how


# ----------------------------------------------------------------------
# チルトシフト（ミニチュア風）加工
# ----------------------------------------------------------------------
TILT_DEFAULTS = {"cx": 0.5, "cy": 0.62, "angle": 0, "band": 14, "trans": 22, "blur": 55,
                 "sat": 145, "con": 115, "bri": 103}


def open_for_edit(path):
    """加工用に写真を開く（向きを直した RGB の Pillow 画像）"""
    from PIL import ImageOps
    if os.path.splitext(path)[1].lower() not in HEIF_EXTS:
        try:
            with Image.open(path) as im:
                im.load()
                icc = im.info.get("icc_profile")
                exif = im.getexif()
                out = ImageOps.exif_transpose(im).convert("RGB")
            return out, icc, exif
        except Exception:
            pass
    img, _err = load_image(path)       # HEIC など Pillow で開けないもの
    if img.isNull():
        return None, None, None
    q = img.convertToFormat(QImage.Format_RGB888)
    out = Image.frombytes("RGB", (q.width(), q.height()), bytes(q.constBits()),
                          "raw", "RGB", q.bytesPerLine())
    return out, None, None


def _band_mask(w, h, cx, cy, angle, half, trans):
    """ピントの帯の外ほど白くなる（＝ぼける）マスク。小さく作って大きくする"""
    k = min(1.0, 900 / max(w, h))
    sw, sh = max(1, int(w * k)), max(1, int(h * k))
    half_s, trans_s = half * k, max(1.0, trans * k)
    d = int(math.hypot(sw, sh)) + 4
    n = 2 * d
    vals = bytes(0 if abs(i - d) <= half_s else min(255, int(255 * (abs(i - d) - half_s) / trans_s))
                 for i in range(n))
    m = Image.frombytes("L", (1, n), vals).resize((n, n))
    m = m.rotate(angle, resample=Image.Resampling.BILINEAR, center=(d, d), fillcolor=255)
    left, top = int(d - cx * sw), int(d - cy * sh)
    m = m.crop((left, top, left + sw, top + sh))
    return m.resize((w, h), Image.Resampling.BILINEAR) if k < 1.0 else m


def _blur(img, r):
    """強いぼかしは小さくしてからかけて速くする"""
    from PIL import ImageFilter
    if r <= 0.5:
        return img
    if r > 8:
        w, h = img.size
        small = img.resize((max(1, w // 4), max(1, h // 4)), Image.Resampling.BILINEAR)
        small = small.filter(ImageFilter.GaussianBlur(r / 4))
        return small.resize((w, h), Image.Resampling.BILINEAR)
    return img.filter(ImageFilter.GaussianBlur(r))


def tilt_shift(img, prm):
    """チルトシフト加工。prm は TILT_DEFAULTS と同じ形（帯・広がり・ぼかしは % で指定）"""
    from PIL import ImageEnhance
    w, h = img.size
    out = img
    if prm["sat"] != 100:
        out = ImageEnhance.Color(out).enhance(prm["sat"] / 100)
    if prm["con"] != 100:
        out = ImageEnhance.Contrast(out).enhance(prm["con"] / 100)
    if prm["bri"] != 100:
        out = ImageEnhance.Brightness(out).enhance(prm["bri"] / 100)
    long_side = max(w, h)
    half = prm["band"] / 100 * h / 2
    trans = max(1.0, prm["trans"] / 100 * h)
    r = prm["blur"] / 100 * long_side * 0.012
    if r <= 0.5:
        return out
    weak, strong = _blur(out, r * 0.45), _blur(out, r)
    m1 = _band_mask(w, h, prm["cx"], prm["cy"], prm["angle"], half, trans)
    m2 = _band_mask(w, h, prm["cx"], prm["cy"], prm["angle"], half + trans * 0.5, trans)
    blurred = Image.composite(strong, weak, m2)      # 帯から離れるほど強くぼかす
    return Image.composite(blurred, out, m1)


# 動画のミニチュア風：コマを減らすとストップモーションアニメのようになる
VIDEO_FPS_MODES = [("ストップモーション（1秒に12コマ）", 12), ("カクカク（1秒に8コマ）", 8),
                   ("もっとカクカク（1秒に5コマ）", 5), ("なめらか（1秒に30コマ）", 30)]
VIDEO_SIZES = [("フルHD（横1920）", 1920), ("HD（横1280・速い）", 1280), ("元の大きさのまま", 0)]
VIDEO_TILT_DEFAULTS = {"speed": 3.0, "fps": 12, "size": 1920, "audio": False}


def video_has_audio(path):
    if not FFPROBE:
        return False
    try:
        r = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "a",
                            "-show_entries", "stream=index", "-of", "csv=p=0", path],
                           capture_output=True, timeout=20)
        return bool(r.stdout.strip())
    except Exception:
        return False


def video_frame_at(path, t, size):
    """動画の t 秒目のコマを Pillow の画像で取り出す（向きは直してある）"""
    if not FFMPEG:
        return None
    try:
        r = subprocess.run(
            [FFMPEG, "-v", "error", "-ss", f"{max(0.0, t):.3f}", "-i", path, "-frames:v", "1",
             "-vf", f"scale={size}:{size}:force_original_aspect_ratio=decrease",
             "-f", "image2pipe", "-vcodec", "png", "-"],
            capture_output=True, timeout=30)
        if r.stdout:
            import io
            with Image.open(io.BytesIO(r.stdout)) as im:
                return im.convert("RGB")
    except Exception:
        pass
    return None


def _even(v):
    return max(2, int(round(v / 2)) * 2)


def video_tilt_args(path, out, prm, opt, w, h, start, end, tmpdir, with_audio):
    """動画をミニチュア風にする ffmpeg の引数と、仕上がりの長さ（秒）を作る。
    w, h は向きを直したあとの大きさ。ぼかしの帯は写真と同じ計算で作ったマスク画像を使う"""
    k = 1.0
    if opt["size"] and max(w, h) > opt["size"]:
        k = opt["size"] / max(w, h)
    ow, oh = _even(w * k), _even(h * k)
    half = prm["band"] / 100 * oh / 2
    trans = max(1.0, prm["trans"] / 100 * oh)
    r = prm["blur"] / 100 * max(ow, oh) * 0.012
    speed = max(1.0, float(opt["speed"]))
    fps = int(opt["fps"])

    chain = [f"setpts=(PTS-STARTPTS)/{speed:g}", f"fps={fps}", f"scale={ow}:{oh}", "setsar=1"]
    eq = []
    if prm["sat"] != 100:
        eq.append(f"saturation={prm['sat'] / 100:.3f}")
    if prm["con"] != 100:
        eq.append(f"contrast={prm['con'] / 100:.3f}")
    if eq:
        chain.append("eq=" + ":".join(eq))
    chain.append("format=gbrp")
    if prm["bri"] != 100:
        b = prm["bri"] / 100
        chain.append(f"colorchannelmixer=rr={b:.3f}:gg={b:.3f}:bb={b:.3f}")

    args = ["-hide_banner", "-v", "error", "-nostats", "-progress", "pipe:1", "-y",
            "-ss", f"{start:.3f}", "-t", f"{max(0.1, end - start):.3f}", "-i", path]
    if r > 0.5:
        m1 = os.path.join(tmpdir, "mask1.png")
        m2 = os.path.join(tmpdir, "mask2.png")
        _band_mask(ow, oh, prm["cx"], prm["cy"], prm["angle"], half, trans).save(m1)
        _band_mask(ow, oh, prm["cx"], prm["cy"], prm["angle"], half + trans * 0.5, trans).save(m2)
        args += ["-i", m1, "-i", m2]
        fg = (f"[0:v]{','.join(chain)},split=3[o][a][b];"
              f"[a]gblur=sigma={r * 0.45:.2f}[w];[b]gblur=sigma={r:.2f}[s];"
              f"[1:v]format=gbrp[m1];[2:v]format=gbrp[m2];"
              f"[w][s][m2]maskedmerge[bl];[o][bl][m1]maskedmerge,format=yuv420p[v]")
    else:
        fg = f"[0:v]{','.join(chain)},format=yuv420p[v]"
    maps = ["-map", "[v]"]
    if with_audio:
        fg += f";[0:a]asetpts=PTS-STARTPTS" + (f",atempo={speed:g}" if speed > 1 else "") + "[au]"
        maps += ["-map", "[au]", "-c:a", "aac", "-b:a", "128k"]
    else:
        maps += ["-an"]
    args += ["-filter_complex", fg] + maps + [
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
        "-map_metadata", "0", "-movflags", "+faststart", out]
    return args, (end - start) / speed


# ----------------------------------------------------------------------
# 似た写真を探す：見た目の指紋（dHash）
# ----------------------------------------------------------------------
def dhash(img):
    """64ビットの「見た目の指紋」。似た写真ほど近い値になる"""
    if img.isNull():
        return None
    g = img.convertToFormat(QImage.Format_Grayscale8).scaled(
        9, 8, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    px = [[g.pixel(x, y) & 0xFF for x in range(9)] for y in range(8)]
    flat = [c for row in px for c in row]
    if max(flat) - min(flat) < 12:
        return None          # ほぼ一色の画像は見た目では比べない
    v = 0
    for y in range(8):
        for x in range(8):
            v = (v << 1) | (1 if px[y][x] > px[y][x + 1] else 0)
    return v


def file_md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ----------------------------------------------------------------------
# 裏で画像を読み込む仕組み（画面が固まらないように）
# ----------------------------------------------------------------------
class LoaderSignals(QObject):
    thumb_done = Signal(int, str, QImage)
    full_done = Signal(str, QImage)


class ThumbTask(QRunnable):
    def __init__(self, gen, path, size, signals):
        super().__init__()
        self.gen, self.path, self.size, self.signals = gen, path, size, signals

    def run(self):
        img = QImage()
        try:
            img = make_thumbnail(self.path, self.size)
        except Exception:
            pass
        try:
            self.signals.thumb_done.emit(self.gen, self.path, img)
        except RuntimeError:
            pass  # アプリ終了中


class FullTask(QRunnable):
    def __init__(self, path, signals):
        super().__init__()
        self.path, self.signals = path, signals

    def run(self):
        img, _ = load_image(self.path)
        try:
            self.signals.full_done.emit(self.path, img)
        except RuntimeError:
            pass


# ----------------------------------------------------------------------
# 写真を大きく表示する部品
# ----------------------------------------------------------------------
class ImageView(QGraphicsView):
    zoomChanged = Signal(float)
    doubleClicked = Signal()
    viewMoved = Signal()        # 拡大率や表示位置が変わった（見比べの連動用）

    def __init__(self, parent=None):
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self._item = QGraphicsPixmapItem()
        self._item.setTransformationMode(Qt.SmoothTransformation)
        self._scene.addItem(self._item)
        self.setBackgroundBrush(QColor(24, 24, 24))
        self.setFrameShape(QFrame.NoFrame)
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.AnchorViewCenter)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.NoFocus)
        self._rot = 0
        self._scale = 1.0
        self._fit = True
        self.upscale_small = False
        self._video = None      # 動画を表示しているときの QGraphicsVideoItem
        self._vsize = None
        self.horizontalScrollBar().valueChanged.connect(lambda *_: self.viewMoved.emit())
        self.verticalScrollBar().valueChanged.connect(lambda *_: self.viewMoved.emit())

    def has_image(self):
        return not self._item.pixmap().isNull() or self._video is not None

    def _content(self):
        """今表示しているもの（写真か動画）の (幅, 高さ, 部品)"""
        if self._video is not None:
            if self._vsize:
                return self._vsize[0], self._vsize[1], self._video
            return 0, 0, self._video
        pm = self._item.pixmap()
        return pm.width(), pm.height(), self._item

    # --- 動画 ---
    def show_video(self, item):
        self._item.setPixmap(QPixmap())
        if item.scene() is None:
            self._scene.addItem(item)
        item.show()
        self._video = item
        self._vsize = None
        self._rot = 0
        self._fit = True

    def set_video_size(self, w, h):
        if self._video is None or w <= 0 or h <= 0:
            return
        self._vsize = (w, h)
        self._video.setSize(QSizeF(w, h))
        self._scene.setSceneRect(QRectF(0, 0, w, h))
        self.fit()

    def hide_video(self):
        if self._video is not None:
            self._video.hide()
        self._video = None
        self._vsize = None

    def set_frame(self, pm):
        """動く画像の次のコマ（大きさや拡大率はそのまま）"""
        self._item.setPixmap(pm)

    def set_image(self, img):
        self.hide_video()
        pm = QPixmap.fromImage(img) if img is not None and not img.isNull() else QPixmap()
        self._item.setPixmap(pm)
        self._item.setTransformOriginPoint(0, 0)
        self._scene.setSceneRect(QRectF(pm.rect()))
        self._rot = 0
        self._fit = True
        self.fit()

    def _apply(self):
        self.resetTransform()
        self.scale(self._scale, self._scale)
        self.rotate(self._rot)
        self.zoomChanged.emit(self._scale)

    def fit_scale(self):
        """画面に合わせたときの拡大率"""
        w, h, _it = self._content()
        if not w or not h:
            return 1.0
        if self._rot % 180:
            w, h = h, w
        vw, vh = max(1, self.viewport().width() - 4), max(1, self.viewport().height() - 4)
        s = min(vw / w, vh / h)
        # 動画は小さくても画面に合わせて大きく見せる
        if not self.upscale_small and self._video is None:
            s = min(s, 1.0)
        return s

    def fit(self):
        self._fit = True
        w, h, item = self._content()
        if not w or not h:
            self.resetTransform()
            return
        self._scale = self.fit_scale()
        self._apply()
        self.centerOn(item)

    def actual_size(self):
        self._fit = False
        self._scale = 1.0
        self._apply()
        self.centerOn(self._content()[2])

    def set_scale(self, s):
        """拡大率を直接決める（見比べの連動用）"""
        s = max(0.02, min(32.0, s))
        self._fit = False
        self._scale = s
        self._apply()

    def zoom(self, factor):
        if not self.has_image():
            return
        new = max(0.02, min(32.0, self._scale * factor))
        factor = new / self._scale
        self._fit = False
        self._scale = new
        self.scale(factor, factor)
        self.zoomChanged.emit(self._scale)

    def rotate_by(self, deg):
        self._rot = (self._rot + deg) % 360
        if self._fit:
            self.fit()
        else:
            self._apply()

    def zoom_percent(self):
        return self._scale * 100

    def wheelEvent(self, e):
        d = e.angleDelta().y()
        if d:
            self.zoom(1.15 if d > 0 else 1 / 1.15)
        e.accept()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self._fit:
            self.fit()

    def mouseDoubleClickEvent(self, e):
        self.doubleClicked.emit()


# ----------------------------------------------------------------------
# ビューア窓（大きく表示・スライドショー）
# ----------------------------------------------------------------------
class ViewerWindow(QMainWindow):
    currentChanged = Signal(str)
    fileTrashed = Signal(str)
    fileRotated = Signal(str)
    favoriteChanged = Signal(str)

    CACHE_MAX = 6

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.paths = []
        self.index = -1
        self._cache = OrderedDict()
        self._pending = set()
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(2)
        self._signals = LoaderSignals()
        self._signals.full_done.connect(self._on_prefetched)
        self.setWindowTitle(APP_NAME)
        self.resize(1100, 760)

        central = QWidget()
        lay = QVBoxLayout(central)
        lay.setContentsMargins(0, 0, 0, 0)
        self.view = ImageView()
        self.view.upscale_small = settings.value("upscale_small", False, type=bool)
        lay.addWidget(self.view)
        # 動画の操作バー（動画のときだけ出す）
        self.vbar = QWidget()
        vl = QHBoxLayout(self.vbar)
        vl.setContentsMargins(8, 4, 8, 4)
        self.play_btn = QToolButton()
        self._ic_play = theme_icon(["media-playback-start"], QStyle.SP_MediaPlay)
        self._ic_pause = theme_icon(["media-playback-pause"], QStyle.SP_MediaPause)
        self.play_btn.setIcon(self._ic_pause)
        self.play_btn.setToolTip("再生／一時停止（Space）")
        self.play_btn.clicked.connect(self.toggle_play)
        vl.addWidget(self.play_btn)
        self.seek = QSlider(Qt.Horizontal)
        self.seek.setRange(0, 0)
        self.seek.sliderMoved.connect(lambda v: self.player and self.player.setPosition(v))
        vl.addWidget(self.seek, 1)
        self.time_label = QLabel("0:00 / 0:00")
        vl.addWidget(self.time_label)
        self.vbar.hide()
        lay.addWidget(self.vbar)
        self.setCentralWidget(central)
        self.player = None
        self._slideshow_on = False

        # 写真の上に重ねる情報表示
        self.overlay = QLabel(self.view)
        self.overlay.setStyleSheet(
            "QLabel{background:rgba(0,0,0,170);color:#eee;padding:8px 12px;"
            "border-radius:6px;font-size:10.5pt}")
        self.overlay.setTextFormat(Qt.RichText)
        self.overlay.hide()
        self.overlay.move(12, 12)

        # 大きな文字の一時メッセージ（スライドショー開始など）
        self.toast = QLabel(self.view)
        self.toast.setStyleSheet(
            "QLabel{background:rgba(0,0,0,180);color:white;padding:10px 18px;"
            "border-radius:8px;font-size:13pt}")
        self.toast.hide()
        self._toast_timer = QTimer(self, singleShot=True, timeout=self.toast.hide)

        self.slide_timer = QTimer(self, timeout=self._slide_next)
        self.movie = None

        self._build_actions()
        self.view.zoomChanged.connect(lambda *_: self._update_status())
        self.view.doubleClicked.connect(self.toggle_fullscreen)

        self.status = QLabel()
        self.statusBar().addWidget(self.status, 1)
        self.zoom_label = QLabel()
        self.statusBar().addPermanentWidget(self.zoom_label)

        geo = settings.value("viewer_geometry")
        if geo is not None:
            self.restoreGeometry(geo)

    # --- 操作ボタン・キー ---
    def _act(self, text, keys, slot, icon=None, checkable=False):
        a = QAction(text, self)
        if keys:
            a.setShortcuts([QKeySequence(k) for k in keys])
        if icon is not None:
            a.setIcon(icon)
        a.setCheckable(checkable)
        a.triggered.connect(slot)
        self.addAction(a)
        return a

    def _build_actions(self):
        S = QStyle.StandardPixmap
        tb = QToolBar("操作")
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        tb.setIconSize(QSize(22, 22))
        self.addToolBar(Qt.BottomToolBarArea, tb)
        self.toolbar = tb

        self.a_prev = self._act("前へ", ["Left", "PgUp", "Backspace"], self.prev,
                                theme_icon(["go-previous"], S.SP_ArrowLeft))
        self.a_space = self._act("次へ／再生", ["Space"], self._space)
        self.a_extplay = self._act("動画を別のプレイヤーで開く", ["Return", "Enter"], self.open_external)
        self.a_next = self._act("次へ", ["Right", "PgDown"], self.next,
                                theme_icon(["go-next"], S.SP_ArrowRight))
        self.a_first = self._act("最初", ["Home"], lambda: self.show_index(0))
        self.a_last = self._act("最後", ["End"], lambda: self.show_index(len(self.paths) - 1))
        self.a_zin = self._act("拡大", ["+", "=", "Ctrl++"], lambda: self.view.zoom(1.25),
                               theme_icon(["zoom-in"], S.SP_ArrowUp))
        self.a_zout = self._act("縮小", ["-", "Ctrl+-"], lambda: self.view.zoom(0.8),
                                theme_icon(["zoom-out"], S.SP_ArrowDown))
        self.a_fit = self._act("全体", ["0", "Ctrl+0"], self.view.fit,
                               theme_icon(["zoom-fit-best"], S.SP_TitleBarMaxButton))
        self.a_1x = self._act("等倍", ["1"], self.view.actual_size,
                              theme_icon(["zoom-original"], S.SP_TitleBarNormalButton))
        self.a_rl = self._act("左回転", ["L", "Ctrl+L"], lambda: self._rotate(-90),
                              theme_icon(["object-rotate-left"], S.SP_BrowserReload))
        self.a_rr = self._act("右回転", ["R", "Ctrl+R"], lambda: self._rotate(90),
                              theme_icon(["object-rotate-right"], S.SP_BrowserReload))
        self.a_saverot = self._act("向きを保存", ["Ctrl+S"], self.save_rotation,
                                   theme_icon(["document-save"], S.SP_DialogSaveButton))
        self.a_saverot.setEnabled(False)
        self.a_slide = self._act("スライドショー", ["S", "F5"], self.toggle_slideshow,
                                 theme_icon(["media-playback-start"], S.SP_MediaPlay), True)
        self.a_full = self._act("全画面", ["F", "F11"], self.toggle_fullscreen,
                                theme_icon(["view-fullscreen"], S.SP_TitleBarMaxButton))
        self.a_info = self._act("撮影情報", ["I"], self.toggle_overlay,
                                theme_icon(["dialog-information"], S.SP_MessageBoxInformation), True)
        self.a_trash = self._act("ゴミ箱へ", ["Delete"], self.trash_current,
                                 theme_icon(["user-trash"], S.SP_TrashIcon))
        self.a_tilt = self._act("ミニチュア風", ["T", "Ctrl+T"], self.tilt_current,
                                theme_icon(["applications-graphics", "image-x-generic"],
                                           S.SP_FileDialogContentsView))
        self.a_fav = self._act("お気に入り", ["*", "Ctrl+D"], self.toggle_favorite,
                               theme_icon(["starred", "emblem-favorite", "bookmark-new"],
                                          S.SP_DialogYesButton), True)
        self.a_close = self._act("閉じる", ["Esc"], self.on_escape)

        for a in (self.a_prev, self.a_next, None, self.a_zout, self.a_zin, self.a_fit,
                  self.a_1x, None, self.a_rl, self.a_rr, self.a_saverot, None, self.a_slide, self.a_full,
                  self.a_info, None, self.a_tilt, self.a_fav, self.a_trash):
            if a is None:
                tb.addSeparator()
            else:
                tb.addAction(a)

    # --- 表示 ---
    def open_list(self, paths, index, slideshow=False):
        self.paths = list(paths)
        self._cache.clear()
        self.show_index(index)
        if not self.isVisible():
            self.show()
        self.raise_()
        self.activateWindow()
        if slideshow:
            if not self.isFullScreen():
                self.toggle_fullscreen()
            self.start_slideshow()

    def _get_image(self, path):
        if is_video(path):
            return QImage()
        if path in self._cache:
            self._cache.move_to_end(path)
            return self._cache[path]
        img, err = load_image(path)
        self._put_cache(path, img)
        return img

    def _put_cache(self, path, img):
        self._cache[path] = img
        self._cache.move_to_end(path)
        while len(self._cache) > self.CACHE_MAX:
            self._cache.popitem(last=False)

    def _prefetch(self):
        for d in (1, -1, 2):
            i = self.index + d
            if 0 <= i < len(self.paths):
                p = self.paths[i]
                if is_video(p):
                    continue
                if p not in self._cache and p not in self._pending:
                    self._pending.add(p)
                    self._pool.start(FullTask(p, self._signals))

    def _on_prefetched(self, path, img):
        self._pending.discard(path)
        if path in self.paths and path not in self._cache:
            self._put_cache(path, img)

    def show_index(self, i):
        if not self.paths:
            self.view.set_image(None)
            self.status.setText("表示する写真がありません")
            return
        i = max(0, min(len(self.paths) - 1, i))
        self.index = i
        path = self.paths[i]
        self._stop_movie()
        self._stop_video()
        if is_video(path):
            self._show_video(path)
            img = None
        else:
            img = self._get_image(path)
            self.view.set_image(img)
            self._start_movie(path)
            if self._slideshow_on and not self.slide_timer.isActive():
                self.slide_timer.start(self.interval_ms())
        self.a_saverot.setEnabled(False)
        self.a_fav.setChecked(FAV is not None and FAV.has(path))
        if img is not None and img.isNull():
            self.show_toast("この画像は開けませんでした")
        self.setWindowTitle(f"{os.path.basename(path)} - {APP_NAME}")
        self._update_status()
        if self.overlay.isVisible():
            self._update_overlay()
        self.currentChanged.emit(path)
        self._prefetch()

    # --- 動画 ---
    def _ensure_player(self):
        if self.player is None and HAS_MM:
            self.player = QMediaPlayer(self)
            if not os.environ.get("NAGAMEMADO_NO_AUDIO"):     # 音の出ない環境での確認用
                self.audio = QAudioOutput(self)
                self.player.setAudioOutput(self.audio)
            self.vitem = QGraphicsVideoItem()
            self.vitem.nativeSizeChanged.connect(
                lambda sz: self.view.set_video_size(sz.width(), sz.height()))
            self.player.setVideoOutput(self.vitem)
            self.player.positionChanged.connect(self._on_position)
            self.player.durationChanged.connect(lambda d: self.seek.setRange(0, d))
            self.player.playbackStateChanged.connect(
                lambda st: self.play_btn.setIcon(self._ic_pause if st == QMediaPlayer.PlayingState
                                                 else self._ic_play))
            self.player.mediaStatusChanged.connect(self._on_media_status)
            self.player.errorOccurred.connect(
                lambda *_: self.show_toast("この動画は再生できませんでした（Enter で別のプレイヤー）", 3000))
        return self.player

    def _show_video(self, path):
        if self._ensure_player() is None:
            # 再生の部品が無いときはサムネイルを出して、別のプレイヤーで開けるようにする
            self.view.set_image(make_thumbnail(path, 512))
            self.show_toast("動画です。Enter で動画プレイヤーを開きます", 3000)
            return
        if self._slideshow_on:
            self.slide_timer.stop()      # 動画は最後まで流してから次へ
        self.view.show_video(self.vitem)
        m = video_meta(path)
        if m.get("width"):
            self.view.set_video_size(m["width"], m["height"])
        self.vbar.show()
        self.player.setSource(QUrl.fromLocalFile(path))
        self.player.play()

    def _stop_video(self):
        if self.player is not None:
            self.player.stop()
            self.player.setSource(QUrl())
        self.view.hide_video()
        self.vbar.hide()

    def _on_position(self, pos):
        if not self.seek.isSliderDown():
            self.seek.setValue(pos)
        self.time_label.setText(f"{fmt_duration(pos / 1000)} / {fmt_duration(self.player.duration() / 1000)}")

    def _on_media_status(self, st):
        if st == QMediaPlayer.EndOfMedia and self._slideshow_on:
            self._slide_next()

    def toggle_play(self):
        if self.player is None:
            return
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            if self.player.mediaStatus() == QMediaPlayer.EndOfMedia:
                self.player.setPosition(0)
            self.player.play()

    def _current_is_video(self):
        return 0 <= self.index < len(self.paths) and is_video(self.paths[self.index])

    def _space(self):
        if self._current_is_video() and self.player is not None:
            self.toggle_play()
        else:
            self.next()

    def open_external(self):
        if self._current_is_video():
            if self.player is not None:
                self.player.pause()
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.paths[self.index]))

    # --- 動く画像（GIF など） ---
    def _start_movie(self, path):
        r = QImageReader(path)
        if not (r.supportsAnimation() and r.imageCount() != 1):
            return
        m = QMovie(path)
        if not m.isValid():
            return
        m.setCacheMode(QMovie.CacheAll)
        m.frameChanged.connect(lambda *_: self.view.set_frame(m.currentPixmap()))
        self.movie = m
        m.start()

    def _stop_movie(self):
        if self.movie is not None:
            self.movie.stop()
            self.movie.deleteLater()
            self.movie = None

    def tilt_current(self):
        if 0 <= self.index < len(self.paths) and is_media(self.paths[self.index]):
            self.stop_slideshow(True)
            if self.player is not None:
                self.player.pause()
            main = next((w for w in QApplication.topLevelWidgets() if isinstance(w, MainWindow)), None)
            if main is not None:
                main.tilt_selected(self.paths[self.index])

    # --- お気に入り ---
    def toggle_favorite(self):
        if FAV is None or not (0 <= self.index < len(self.paths)):
            return
        p = self.paths[self.index]
        on = not FAV.has(p)
        FAV.set([p], on)
        self.a_fav.setChecked(on)
        self._update_status()
        self.favoriteChanged.emit(p)
        self.show_toast("★ お気に入りに入れました" if on else "お気に入りから外しました")

    def _update_status(self):
        if 0 <= self.index < len(self.paths):
            p = self.paths[self.index]
            pm = self.view._item.pixmap()
            dims = f"{pm.width()} × {pm.height()}" if not pm.isNull() else "—"
            if is_video(p):
                m = video_meta(p)
                dims = "動画 " + fmt_duration(m.get("duration", 0))
            star = "★ " if FAV is not None and FAV.has(p) else ""
            self.status.setText(f"{self.index + 1} / {len(self.paths)}　{star}{os.path.basename(p)}　{dims}")
        self.zoom_label.setText(f"{self.view.zoom_percent():.0f}%")

    def next(self):
        if self.index < len(self.paths) - 1:
            self.show_index(self.index + 1)
        else:
            self.show_toast("最後の写真です")

    def prev(self):
        if self.index > 0:
            self.show_index(self.index - 1)
        else:
            self.show_toast("最初の写真です")

    # --- 回転して保存 ---
    def _rotate(self, deg):
        self.view.rotate_by(deg)
        rot = self.view._rot
        p = self.paths[self.index] if 0 <= self.index < len(self.paths) else ""
        self.a_saverot.setEnabled(rot != 0 and can_rotate_save(p))
        if rot != 0 and can_rotate_save(p):
            self.show_toast("この向きで保存するには Ctrl+S（「向きを保存」）", 2200)

    def save_rotation(self):
        if not (0 <= self.index < len(self.paths)):
            return
        rot = self.view._rot
        if rot == 0:
            return
        path = self.paths[self.index]
        steps = {90: [True], 180: [True, True], 270: [False]}[rot]
        ok, how = True, ""
        for cw in steps:
            ok, how = rotate_and_save(path, cw)
            if not ok:
                break
        if not ok:
            QMessageBox.warning(self, "向きを保存", how)
            return
        self._cache.pop(path, None)
        self._pending.discard(path)
        self.show_index(self.index)
        self.fileRotated.emit(path)
        self.show_toast(f"向きを保存しました ― {how}", 2500)

    def show_toast(self, text, ms=1500):
        self.toast.setText(text)
        self.toast.adjustSize()
        self.toast.move((self.view.width() - self.toast.width()) // 2,
                        self.view.height() - self.toast.height() - 30)
        self.toast.show()
        self.toast.raise_()
        self._toast_timer.start(ms)

    # --- 撮影情報の重ね表示 ---
    def toggle_overlay(self):
        if self.overlay.isVisible():
            self.overlay.hide()
            self.a_info.setChecked(False)
        else:
            self._update_overlay()
            self.overlay.show()
            self.a_info.setChecked(True)

    def _update_overlay(self):
        if not (0 <= self.index < len(self.paths)):
            return
        p = self.paths[self.index]
        rows = [r for r in basic_info(p) if r[0] in ("ファイル名", "画素数", "ファイルサイズ")]
        ex, _ = read_exif(p)
        rows += ex
        html = "<table>" + "".join(
            f"<tr><td style='color:#aaa;padding-right:10px'>{k}</td><td>{v}</td></tr>"
            for k, v in rows) + "</table>"
        self.overlay.setText(html)
        self.overlay.adjustSize()

    # --- スライドショー ---
    def interval_ms(self):
        return int(float(self.settings.value("slide_interval", 4)) * 1000)

    def start_slideshow(self):
        self._slideshow_on = True
        if not self._current_is_video():
            self.slide_timer.start(self.interval_ms())
        self.a_slide.setChecked(True)
        self.a_slide.setText("停止")
        self.show_toast(f"▶ スライドショー（{self.interval_ms() / 1000:g}秒ごと）　S / Esc で止めます", 2500)

    def stop_slideshow(self, quiet=False):
        was = self._slideshow_on
        self._slideshow_on = False
        self.slide_timer.stop()
        if was and not quiet:
            self.show_toast("■ スライドショーを止めました")
        self.a_slide.setChecked(False)
        self.a_slide.setText("スライドショー")

    def toggle_slideshow(self):
        if self._slideshow_on:
            self.stop_slideshow()
        else:
            self.start_slideshow()

    def _slide_next(self):
        if not self.paths:
            self.stop_slideshow(True)
            return
        loop = self.settings.value("slide_loop", True, type=bool)
        if self.index < len(self.paths) - 1:
            self.show_index(self.index + 1)
        elif loop:
            self.show_index(0)
        else:
            self.stop_slideshow()

    # --- 全画面 ---
    def toggle_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()
            self.toolbar.show()
            self.statusBar().show()
        else:
            self.toolbar.hide()
            self.statusBar().hide()
            self.showFullScreen()

    def on_escape(self):
        if self._slideshow_on:
            self.stop_slideshow()
        elif self.isFullScreen():
            self.toggle_fullscreen()
        else:
            self.close()

    # --- ゴミ箱へ ---
    def trash_current(self):
        if not (0 <= self.index < len(self.paths)):
            return
        was_running = self._slideshow_on
        self.stop_slideshow(True)
        p = self.paths[self.index]
        r = QMessageBox.question(self, "ゴミ箱へ移動",
                                 f"「{os.path.basename(p)}」をゴミ箱へ移動しますか？",
                                 QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
        if r != QMessageBox.Yes:
            if was_running:
                self.start_slideshow()
            return
        if not move_to_trash(p):
            QMessageBox.warning(self, "失敗", "ゴミ箱へ移動できませんでした。")
            return
        self._cache.pop(p, None)
        del self.paths[self.index]
        self.fileTrashed.emit(p)
        if not self.paths:
            self.view.set_image(None)
            self.close()
            return
        self.show_index(min(self.index, len(self.paths) - 1))
        self.show_toast("ゴミ箱へ移動しました")

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.toast.isVisible():
            self.toast.move((self.view.width() - self.toast.width()) // 2,
                            self.view.height() - self.toast.height() - 30)

    def closeEvent(self, e):
        self._stop_movie()
        self._stop_video()
        self.stop_slideshow(True)
        if self.isFullScreen():
            self.showNormal()
            self.toolbar.show()
            self.statusBar().show()
        self.settings.setValue("viewer_geometry", self.saveGeometry())
        super().closeEvent(e)


# ----------------------------------------------------------------------
# マウスを乗せたサムネイルが「ポン」と大きくなる部品
# ----------------------------------------------------------------------
class HoverPopup(QLabel):
    """メイン窓の上に重ねて表示する拡大サムネイル（クリックは下に素通り）"""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setScaledContents(True)
        self.setStyleSheet("QLabel{background:#222;border:3px solid #3a3a3a;border-radius:3px}")
        self.anim = QPropertyAnimation(self, b"geometry", self)
        self.anim.setDuration(160)
        self.anim.setEasingCurve(QEasingCurve.OutBack)   # 少し行き過ぎて戻る「ポン」の動き
        self.path = None
        self.hide()

    def pop(self, path, pixmap, start_rect, target_rect):
        self.path = path
        self.setPixmap(pixmap)
        self.anim.stop()
        self.setGeometry(start_rect)
        self.show()
        self.raise_()
        self.anim.setStartValue(start_rect)
        self.anim.setEndValue(target_rect)
        self.anim.start()

    def update_pixmap(self, path, pixmap):
        if self.isVisible() and path == self.path:
            self.setPixmap(pixmap)

    def dismiss(self):
        self.anim.stop()
        self.path = None
        self.hide()


# ----------------------------------------------------------------------
# 地図で見る：位置情報の読み取り
# ----------------------------------------------------------------------
def read_gps(path):
    """(緯度, 経度, 撮影日時文字列) を返す。位置情報が無ければ None。覚えていればそれを使う"""
    try:
        st = os.stat(path)
    except OSError:
        return None
    e = META.get(path, st) if META else None
    if e and e["gps"] is not None:
        if e["gps"] == "-":
            return None
        lat, lon = (float(v) for v in e["gps"].split(","))
        return lat, lon, e["taken"] or ""
    r = _read_gps_raw(path)
    if META:
        if r:
            t = r[2] if re.match(r"^\d{4}:\d{2}:\d{2}", r[2] or "") else ""
            META.put(path, st, gps=f"{r[0]:.7f},{r[1]:.7f}", taken=t)
        else:
            META.put(path, st, gps="-")
    return r


def _read_gps_raw(path):
    if is_video(path):
        m = video_meta(path)
        return (m["lat"], m["lon"], m.get("taken", "")) if "lat" in m else None
    d = get_exif(path)
    if not d:
        return None
    gps = d["gps"]
    try:
        if 2 not in gps or 4 not in gps:
            return None
        lat = _dms_to_deg(gps[2], gps.get(1, "N"))
        lon = _dms_to_deg(gps[4], gps.get(3, "E"))
        if lat is None or lon is None or (abs(lat) < 1e-6 and abs(lon) < 1e-6):
            return None
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            return None
        dt = _clean(d["exif"].get(36867) or d["base"].get(306) or "")
        return lat, lon, dt
    except Exception:
        return None


def pretty_date(dt):
    try:
        d = datetime.datetime.strptime(dt, "%Y:%m:%d %H:%M:%S")
        return d.strftime("%Y/%m/%d %H:%M")
    except Exception:
        return ""


def route_to_gpx(points, name):
    """撮影順の写真 [(path, lat, lon, 'YYYY:MM:DD HH:MM:SS')] を GPX の文字列にする（日ごとに区切る）"""
    from xml.sax.saxutils import escape, quoteattr
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<gpx version="1.1" creator="Nagamemado" xmlns="http://www.topografix.com/GPX/1/1">',
           f"  <metadata><name>{escape(name)}</name><time>{now}</time></metadata>",
           f"  <trk><name>{escape(name)}</name>"]
    day = None
    for path, lat, lon, dt in points:
        try:
            local = datetime.datetime.strptime(dt, "%Y:%m:%d %H:%M:%S")
            utc = local.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            continue
        if dt[:10] != day:
            if day is not None:
                out.append("    </trkseg>")
            out.append("    <trkseg>")
            day = dt[:10]
        out.append(f'      <trkpt lat="{lat:.7f}" lon="{lon:.7f}"><time>{utc}</time>'
                   f"<name>{escape(os.path.basename(path))}</name></trkpt>")
    if day is not None:
        out.append("    </trkseg>")
    out += ["  </trk>", "</gpx>", ""]
    return "\n".join(out)


class GpsSignals(QObject):
    found = Signal(int, list, int)   # 世代, [(path, lat, lon, 日時)], 読んだ枚数
    done = Signal(int, int)


class GpsScanTask(QRunnable):
    def __init__(self, gen, paths, signals):
        super().__init__()
        self.gen, self.paths, self.signals = gen, paths, signals
        self.cancelled = False

    def run(self):
        batch = []
        try:
            for i, p in enumerate(self.paths, 1):
                if self.cancelled:
                    return
                g = read_gps(p)
                if g:
                    batch.append((p,) + g)
                if len(batch) >= 30 or (i % 200 == 0):
                    self.signals.found.emit(self.gen, batch, i)
                    batch = []
            self.signals.found.emit(self.gen, batch, len(self.paths))
            if META:
                META.flush()
            self.signals.done.emit(self.gen, len(self.paths))
        except RuntimeError:
            pass  # アプリ終了中


# ----------------------------------------------------------------------
# 地図で見る：地理院タイルの地図
# ----------------------------------------------------------------------
TILE = 256
MIN_Z, MAX_Z = 3, 18
TILE_BASE = os.environ.get("NAGAMEMADO_TILE_BASE", "https://cyberjapandata.gsi.go.jp/xyz")
TILE_MAX_INFLIGHT = 8          # 同時に頼む地図の枚数
TILE_TIMEOUT_MS = 15000        # これ以上返事が無ければやり直す
TILE_MAX_TRIES = 5
TILE_SOURCES = [   # 表示名, 地理院タイルの名前, 拡張子
    ("標準地図", "std", "png"),
    ("淡色地図", "pale", "png"),
    ("写真", "seamlessphoto", "jpg"),
]


def lonlat_to_world(lon, lat, z):
    n = TILE * (2 ** z)
    lat = max(-85.0511, min(85.0511, lat))
    s = math.sin(math.radians(lat))
    x = (lon + 180.0) / 360.0 * n
    y = (0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * n
    return x, y


class MapView(QWidget):
    photoActivated = Signal(list, int)   # 開く写真の一覧, 何枚目か
    viewChanged = Signal()               # 見ている範囲が変わった
    MARK = 56          # 地図上のサムネイルの大きさ
    POP = 300          # ポンと大きくしたときの大きさ

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumSize(400, 300)
        self.source = TILE_SOURCES[0]
        self.z = 5
        self.cx, self.cy = lonlat_to_world(137.0, 37.0, self.z)
        self.photos = []        # (path, lat, lon, 日時)
        self.clusters = []      # (wx, wy, [写真の番号])
        self._cluster_z = None
        self._marker_rects = []
        self.message = ""
        self.net_error = False

        self.tiles = OrderedDict()
        self.tile_pending = {}
        self.tile_fail = {}        # key -> (失敗した回数, 次にやり直す時刻)
        self._wanted = []          # この描画で欲しかった地図
        self._aborted = set()      # こちらから取りやめたもの
        self.last_error = ""
        self._retry_timer = QTimer(self, singleShot=True, timeout=self.update)
        self.nam = QNetworkAccessManager(self)
        cache = QNetworkDiskCache(self)
        cdir = QStandardPaths.writableLocation(QStandardPaths.CacheLocation)
        cache.setCacheDirectory(os.path.join(cdir or os.path.expanduser("~/.cache/nagamemado"), "tiles"))
        cache.setMaximumCacheSize(300 * 1024 * 1024)
        self.nam.setCache(cache)

        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(3)
        self.thumbs = {}
        self.thumb_pending = set()
        self.sig = LoaderSignals()
        self.sig.thumb_done.connect(self._on_thumb)
        self.hover_cache = OrderedDict()
        self.hover_pending = set()
        self.hsig = LoaderSignals()
        self.hsig.thumb_done.connect(self._on_hover_img)

        self.popup = HoverPopup(self)
        self._hover_cluster = None
        self._hover_info = None
        self._hover_timer = QTimer(self, singleShot=True, interval=200, timeout=self._show_hover)
        self._drag = None
        self._moved = False
        self._wheel_acc = 0
        self.selected = set()      # 一覧で選んでいる写真
        self._last_view = None
        self.show_route = False    # 撮影順に線でつなぐ

    # --- 写真データ ---
    def clear_photos(self):
        self.photos = []
        self._cluster_z = None
        self._hover_cancel()
        self.update()

    def add_photos(self, items):
        self.photos.extend(items)
        self.photos.sort(key=lambda t: (t[3] or "9999", natural_key(os.path.basename(t[0]))))
        self._cluster_z = None
        self.update()

    def remove_path(self, path):
        n = len(self.photos)
        self.photos = [t for t in self.photos if t[0] != path]
        if len(self.photos) != n:
            self._cluster_z = None
            self._hover_cancel()
            self.update()

    # --- 一覧との連動 ---
    def set_selected(self, paths):
        paths = set(paths)
        if paths != self.selected:
            self.selected = paths
            self.update()

    def center_on(self, path):
        """その写真が画面の外にあれば、地図を動かして見せる"""
        for p, lat, lon, _d in self.photos:
            if p == path:
                wx, wy = lonlat_to_world(lon, lat, self.z)
                sx, sy = wx - (self.cx - self.width() / 2), wy - (self.cy - self.height() / 2)
                m = 50
                if not (m < sx < self.width() - m and m < sy < self.height() - m):
                    self.cx, self.cy = wx, wy
                    self._hover_cancel()
                    self.update()
                return True
        return False

    def visible_paths(self):
        left, top = self.cx - self.width() / 2, self.cy - self.height() / 2
        out = set()
        for p, lat, lon, _d in self.photos:
            wx, wy = lonlat_to_world(lon, lat, self.z)
            if 0 <= wx - left <= self.width() and 0 <= wy - top <= self.height():
                out.add(p)
        return out

    def set_source(self, i):
        self.source = TILE_SOURCES[i]
        self.update()

    def reload_tiles(self):
        for key, reply in list(self.tile_pending.items()):
            self._aborted.add(key)
            reply.abort()
        self.tiles.clear()
        self.tile_fail.clear()
        self.net_error = False
        self.last_error = ""
        self.update()

    # --- 位置と拡大率 ---
    def center_lonlat(self):
        n = TILE * (2 ** self.z)
        lon = self.cx / n * 360.0 - 180.0
        lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * self.cy / n))))
        return lon, lat

    def set_zoom(self, nz, anchor=None):
        nz = max(MIN_Z, min(MAX_Z, nz))
        if nz == self.z:
            return
        if anchor is None:
            anchor = QPointF(self.width() / 2, self.height() / 2)
        ax = anchor.x() - self.width() / 2
        ay = anchor.y() - self.height() / 2
        f = 2 ** (nz - self.z)
        self.cx = (self.cx + ax) * f - ax
        self.cy = (self.cy + ay) * f - ay
        self.z = nz
        self._cluster_z = None
        self._hover_cancel()
        self.update()

    def fit_points(self, pts, max_z=16):
        """[(lat, lon)] がすべて見えるように合わせる"""
        if not pts:
            return
        w, h = max(100, self.width() - 120), max(100, self.height() - 120)
        lats = [p[0] for p in pts]
        lons = [p[1] for p in pts]
        z = max_z
        while z > MIN_Z:
            x0, y0 = lonlat_to_world(min(lons), max(lats), z)
            x1, y1 = lonlat_to_world(max(lons), min(lats), z)
            if x1 - x0 <= w and y1 - y0 <= h:
                break
            z -= 1
        x0, y0 = lonlat_to_world(min(lons), max(lats), z)
        x1, y1 = lonlat_to_world(max(lons), min(lats), z)
        self.z = z
        self.cx, self.cy = (x0 + x1) / 2, (y0 + y1) / 2
        self._cluster_z = None
        self._hover_cancel()
        self.update()

    def fit_all(self):
        self.fit_points([(t[1], t[2]) for t in self.photos], max_z=15)

    # --- 地図タイル ---
    def _tile(self, z, x, y):
        """その地図があれば返す。無ければ「欲しいもの」に入れておき、描き終わってから頼む"""
        key = (self.source[1], z, x, y)
        pm = self.tiles.get(key)
        if pm is not None:
            self.tiles.move_to_end(key)
            return pm
        f = self.tile_fail.get(key)
        if f is not None and time.monotonic() < f[1]:
            return None           # 少し待ってからやり直す
        if key not in self.tile_pending:
            self._wanted.append(key)
        return None

    def _request_tiles(self):
        """欲しい地図を、同時に頼みすぎないように少しずつ頼む"""
        for key in self._wanted:
            if len(self.tile_pending) >= TILE_MAX_INFLIGHT:
                break
            if key in self.tile_pending:
                continue
            name, z, x, y = key
            ext = next((e for _t, n, e in TILE_SOURCES if n == name), "png")
            req = QNetworkRequest(QUrl(f"{TILE_BASE}/{name}/{z}/{x}/{y}.{ext}"))
            req.setRawHeader(b"User-Agent", f"Nagamemado/{VERSION}".encode())
            req.setAttribute(QNetworkRequest.CacheLoadControlAttribute, QNetworkRequest.PreferCache)
            req.setAttribute(QNetworkRequest.Http2AllowedAttribute, False)
            req.setTransferTimeout(TILE_TIMEOUT_MS)
            reply = self.nam.get(req)
            self.tile_pending[key] = reply
            reply.finished.connect(lambda k=key, r=reply: self._tile_done(k, r))
        self._wanted = []
        self._schedule_retry()

    def _schedule_retry(self):
        """やり直し待ちの地図があれば、いちばん早い時刻に描き直す"""
        if not self.tile_fail:
            self._retry_timer.stop()
            return
        soon = min(t for _n, t in self.tile_fail.values()) - time.monotonic()
        self._retry_timer.start(max(50, int(soon * 1000) + 50))

    def _tile_done(self, key, reply):
        self.tile_pending.pop(key, None)
        err = reply.error()
        status = reply.attribute(QNetworkRequest.HttpStatusCodeAttribute)
        if key in self._aborted:                       # こちらから取りやめた
            self._aborted.discard(key)
        elif err == QNetworkReply.NoError:
            pm = QPixmap()
            if pm.loadFromData(reply.readAll()):
                self.tiles[key] = pm
                self.tile_fail.pop(key, None)
                if not self.tile_fail:
                    self.net_error = False
                    self.last_error = ""
            else:
                self._tile_failed(key, "地図の画像が壊れていました")
        elif err == QNetworkReply.ContentNotFoundError or status == 404:
            self.tiles[key] = QPixmap()     # その場所の地図は無い（海の上など）
            self.tile_fail.pop(key, None)
        else:                               # 混んでいる・止まった・つながらない → あとでやり直す
            why = reply.errorString()
            if err == QNetworkReply.OperationCanceledError:
                why = "返事が来ないので取りやめました"
            elif status:
                why = f"HTTP {status} {why}"
            self._tile_failed(key, why)
        while len(self.tiles) > 600:
            self.tiles.popitem(last=False)
        reply.deleteLater()
        self.update()

    def _tile_failed(self, key, why):
        n = self.tile_fail.get(key, (0, 0))[0] + 1
        if n >= TILE_MAX_TRIES:
            self.tiles[key] = QPixmap()      # 何度やってもだめなものはあきらめる
            self.tile_fail.pop(key, None)
        else:
            delay = min(60, 2 * 2 ** (n - 1))   # 2秒・4秒・8秒…と間をあける
            self.tile_fail[key] = (n, time.monotonic() + delay)
        self.net_error = True
        self.last_error = why
        self._schedule_retry()
        print(f"[ながめ窓] 地図 {key} を読み込めませんでした（{n}回目）：{why}", file=sys.stderr)

    def _fallback(self, z, x, y):
        """まだ届いていないタイルの代わりに、粗い地図を拡大して使う"""
        for d in range(1, 5):
            pz = z - d
            if pz < 0:
                break
            pm = self.tiles.get((self.source[1], pz, x >> d, y >> d))
            if pm is not None and not pm.isNull():
                sub = TILE >> d
                return pm, QRectF((x - ((x >> d) << d)) * sub, (y - ((y >> d) << d)) * sub, sub, sub)
        return None, None

    # --- 写真のまとめ（近い写真をひとまとめ） ---
    def _recluster(self):
        # 画面上で近すぎる写真（マーク1個分以内）を1つの束にまとめる
        cell = self.MARK + 20
        grid = {}
        groups = []     # [合計x, 合計y, [番号], 種のx, 種のy]
        for i, (_p, lat, lon, _d) in enumerate(self.photos):
            wx, wy = lonlat_to_world(lon, lat, self.z)
            gx, gy = int(wx // cell), int(wy // cell)
            best, bd = None, cell * cell
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for gi in grid.get((gx + dx, gy + dy), ()):
                        g = groups[gi]
                        d = (g[3] - wx) ** 2 + (g[4] - wy) ** 2
                        if d < bd:
                            best, bd = gi, d
            if best is None:
                grid.setdefault((gx, gy), []).append(len(groups))
                groups.append([wx, wy, [i], wx, wy])
            else:
                g = groups[best]
                g[0] += wx
                g[1] += wy
                g[2].append(i)
        self.clusters = [(sx / len(ix), sy / len(ix), ix) for sx, sy, ix, _a, _b in groups]
        self.clusters.sort(key=lambda c: c[1])   # 下にあるものを手前に描く
        self._cluster_z = self.z

    # --- 描画 ---
    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.fillRect(self.rect(), QColor(232, 232, 228))
        w, h = self.width(), self.height()
        n = 2 ** self.z
        left, top = self.cx - w / 2, self.cy - h / 2
        visible = set()
        self._wanted = []
        for ty in range(math.floor(top / TILE), math.floor((top + h) / TILE) + 1):
            if ty < 0 or ty >= n:
                continue
            for tx in range(math.floor(left / TILE), math.floor((left + w) / TILE) + 1):
                x = tx % n
                target = QRectF(round(tx * TILE - left), round(ty * TILE - top), TILE, TILE)
                visible.add((self.source[1], self.z, x, ty))
                pm = self._tile(self.z, x, ty)
                if pm is not None and not pm.isNull():
                    p.drawPixmap(target.topLeft(), pm)
                else:
                    fpm, src = self._fallback(self.z, x, ty)
                    if fpm is not None:
                        p.drawPixmap(target, fpm, src)
        # 見えなくなったタイルの読み込みはやめる
        for key, reply in list(self.tile_pending.items()):
            if key not in visible:
                self._aborted.add(key)
                reply.abort()
        # 画面の真ん中に近い地図から頼む
        cx, cy = w / 2, h / 2
        self._wanted.sort(key=lambda k: abs(k[2] * TILE - left + TILE / 2 - cx)
                          + abs(k[3] * TILE - top + TILE / 2 - cy))
        QTimer.singleShot(0, self._request_tiles)

        if self.show_route:
            self._draw_route(p, left, top)
        self._draw_markers(p, left, top)
        if self.show_route:
            self._draw_route_legend(p)
        self._draw_overlay(p)
        p.end()
        view = (round(self.cx), round(self.cy), self.z, w, h, len(self.photos))
        if view != self._last_view:
            self._last_view = view
            self.viewChanged.emit()

    def _draw_markers(self, p, left, top):
        if self._cluster_z != self.z:
            self._recluster()
        self._marker_rects = []
        p.setRenderHint(QPainter.Antialiasing)
        M = self.MARK
        order = list(range(len(self.clusters)))
        if self.selected:     # 選んだ写真のマークは一番手前に
            order.sort(key=lambda ci: any(self.photos[i][0] in self.selected
                                          for i in self.clusters[ci][2]))
        for ci in order:
            wx, wy, idxs = self.clusters[ci]
            sx, sy = wx - left, wy - top
            if sx < -M or sy < -M or sx > self.width() + M or sy > self.height() + M:
                continue
            path = self.photos[idxs[0]][0]
            pm = self.thumbs.get(path)
            if pm is None:
                self._request_thumb(path)
                tw = th = M
            elif pm.isNull():
                tw = th = M
            else:
                k = M / max(pm.width(), pm.height())
                tw, th = max(1, int(pm.width() * k)), max(1, int(pm.height() * k))
            r = QRect(int(sx - tw / 2), int(sy - th / 2), tw, th)
            if len(idxs) > 1:   # 重なった写真の束に見せる
                p.setPen(QPen(QColor(0, 0, 0, 60), 1))
                p.setBrush(QColor(245, 245, 245))
                p.drawRect(r.adjusted(4, -4, 4, -4).adjusted(-3, -3, 3, 3))
            p.setPen(Qt.NoPen)
            if self.selected and any(self.photos[i][0] in self.selected for i in idxs):
                p.setBrush(QColor(255, 120, 0))                       # 一覧で選んだ写真
                p.drawRoundedRect(r.adjusted(-8, -8, 8, 8), 6, 6)
            p.setBrush(QColor(0, 0, 0, 70))
            p.drawRoundedRect(r.adjusted(-2, 0, 4, 5), 3, 3)          # 影
            p.setBrush(QColor(255, 255, 255))
            p.drawRoundedRect(r.adjusted(-3, -3, 3, 3), 3, 3)         # 白い枠
            if pm is not None and not pm.isNull():
                p.drawPixmap(r, pm)
            else:
                p.fillRect(r, QColor(200, 200, 200))
            if len(idxs) > 1:
                txt = str(len(idxs)) if len(idxs) < 1000 else "999+"
                f = QFont(self.font())
                f.setBold(True)
                f.setPointSizeF(8.5)
                p.setFont(f)
                bw = max(20, p.fontMetrics().horizontalAdvance(txt) + 10)
                badge = QRect(r.right() - bw // 2, r.top() - 10, bw, 20)
                p.setPen(QPen(QColor(255, 255, 255), 2))
                p.setBrush(QColor(230, 90, 40))
                p.drawRoundedRect(badge, 10, 10)
                p.setPen(Qt.white)
                p.drawText(badge, Qt.AlignCenter, txt)
            self._marker_rects.append((r.adjusted(-3, -10, 10, 3), ci))

    ROUTE_COLORS = ["#1f77d4", "#e8590c", "#2b9348", "#9c36b5", "#d6336c",
                    "#0b7285", "#a66f00", "#5f3dc4", "#c92a2a", "#2f9e44"]

    def _route_points(self):
        """撮影日時のある写真を、撮影した順に"""
        pts = [t for t in self.photos if t[3]]
        pts.sort(key=lambda t: t[3])
        return pts

    def _draw_route(self, p, left, top):
        pts = self._route_points()
        if len(pts) < 2:
            return
        days = []
        for t in pts:
            d = t[3][:10]
            if not days or days[-1] != d:
                days.append(d)
        color_of = {d: QColor(self.ROUTE_COLORS[i % len(self.ROUTE_COLORS)]) for i, d in enumerate(days)}
        xy = []
        for t in pts:
            wx, wy = lonlat_to_world(t[2], t[1], self.z)
            xy.append((QPointF(wx - left, wy - top), t[3][:10]))
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        for (a, da), (b, db) in zip(xy, xy[1:]):
            if (a - b).manhattanLength() < 1:
                continue
            if da == db:
                pen = QPen(color_of[da], 4)
            else:      # 日をまたぐ移動は点線
                pen = QPen(QColor(90, 90, 90, 200), 2, Qt.DashLine)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.drawLine(a, b)
            dx, dy = b.x() - a.x(), b.y() - a.y()
            ln = math.hypot(dx, dy)
            if ln > 45 and da == db:     # 進む向きの矢印
                ux, uy = dx / ln, dy / ln
                m = QPointF((a.x() + b.x()) / 2, (a.y() + b.y()) / 2)
                tip = QPointF(m.x() + ux * 7, m.y() + uy * 7)
                l1 = QPointF(m.x() - ux * 7 - uy * 6, m.y() - uy * 7 + ux * 6)
                l2 = QPointF(m.x() - ux * 7 + uy * 6, m.y() - uy * 7 - ux * 6)
                path = QPainterPath(tip)
                path.lineTo(l1)
                path.lineTo(l2)
                path.closeSubpath()
                p.fillPath(path, color_of[da])
        p.restore()

    def _draw_route_legend(self, p):
        pts = self._route_points()
        if len(pts) < 2:
            return
        # スタートとゴール（写真のマークより手前に、少し右上にずらして描く）
        left, top = self.cx - self.width() / 2, self.cy - self.height() / 2
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        f = QFont(self.font())
        f.setBold(True)
        f.setPixelSize(12)
        p.setFont(f)
        for t, txt, col in ((pts[0], "S", QColor(46, 160, 67)), (pts[-1], "G", QColor(210, 40, 40))):
            wx, wy = lonlat_to_world(t[2], t[1], self.z)
            r = QRectF(wx - left - 38, wy - top - 38, 24, 24)
            p.setPen(QPen(Qt.white, 2))
            p.setBrush(col)
            p.drawEllipse(r)
            p.setPen(Qt.white)
            p.drawText(r, Qt.AlignCenter, txt)
        p.restore()
        days = []
        for t in pts:
            d = t[3][:10]
            if not days or days[-1] != d:
                days.append(d)
        p.save()
        f = QFont(self.font())
        f.setPointSizeF(9)
        p.setFont(f)
        fm = p.fontMetrics()
        shown = days[:12]
        lines = []
        for i, d in enumerate(shown):
            try:
                txt = datetime.datetime.strptime(d, "%Y:%m:%d").strftime("%Y/%m/%d")
            except ValueError:
                txt = d
            lines.append((QColor(self.ROUTE_COLORS[i % len(self.ROUTE_COLORS)]), txt))
        if len(days) > len(shown):
            lines.append((None, f"ほか {len(days) - len(shown)} 日"))
        h = fm.height() + 4
        box = QRect(10, 10, max(fm.horizontalAdvance("ほか 99 日"), fm.horizontalAdvance("2026/12/31")) + 42,
                    h * (len(lines) + 1) + 8)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 215))
        p.drawRoundedRect(box, 6, 6)
        p.setPen(QColor(40, 40, 40))
        p.drawText(QRect(box.left() + 8, box.top() + 4, box.width(), h), Qt.AlignVCenter, "撮影した日")
        for i, (col, txt) in enumerate(lines, 1):
            y = box.top() + 4 + h * i
            if col is not None:
                p.setPen(QPen(col, 4))
                p.drawLine(box.left() + 10, y + h // 2, box.left() + 26, y + h // 2)
            p.setPen(QColor(40, 40, 40))
            p.drawText(QRect(box.left() + 32, y, box.width(), h), Qt.AlignVCenter, txt)
        p.restore()

    def _draw_overlay(self, p):
        # 出典表示（地理院タイルの利用ルール）
        f = QFont(self.font())
        f.setPointSizeF(8.5)
        p.setFont(f)
        txt = "出典：国土地理院（地理院タイル）"
        fm = p.fontMetrics()
        tr = QRect(0, 0, fm.horizontalAdvance(txt) + 12, fm.height() + 4)
        tr.moveBottomRight(self.rect().bottomRight() - QPoint(2, 2))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 200))
        p.drawRect(tr)
        p.setPen(QColor(60, 60, 60))
        p.drawText(tr, Qt.AlignCenter, txt)

        msg = self.message
        if self.net_error:
            waiting = len(self.tile_fail)
            msg = (f"地図の一部を読み込めませんでした（{self.last_error}）。"
                   + (f"自動でやり直しています… 残り {waiting} 枚" if waiting else
                      "「読み直す」でもう一度試せます"))
        if msg:
            f.setPointSizeF(11)
            p.setFont(f)
            fm = p.fontMetrics()
            mr = QRect(0, 0, fm.horizontalAdvance(msg) + 30, fm.height() + 16)
            mr.moveCenter(QPoint(self.width() // 2, 34))
            p.setBrush(QColor(0, 0, 0, 170))
            p.drawRoundedRect(mr, 8, 8)
            p.setPen(Qt.white)
            p.drawText(mr, Qt.AlignCenter, msg)

    # --- サムネイル ---
    def _request_thumb(self, path):
        if path not in self.thumb_pending:
            self.thumb_pending.add(path)
            self.pool.start(ThumbTask(0, path, self.MARK * 2, self.sig))

    def _on_thumb(self, _g, path, img):
        self.thumb_pending.discard(path)
        self.thumbs[path] = QPixmap.fromImage(img) if not img.isNull() else QPixmap()
        self.update()

    # --- マウス ---
    def _hit(self, pos):
        for r, ci in reversed(self._marker_rects):
            if r.contains(pos):
                return ci
        return None

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = (e.position(), self.cx, self.cy)
            self._moved = False
            self._hover_cancel()
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, e):
        if self._drag is not None and e.buttons() & Qt.LeftButton:
            start, cx, cy = self._drag
            d = e.position() - start
            if abs(d.x()) + abs(d.y()) > 4:
                self._moved = True
            if self._moved:
                self.cx, self.cy = cx - d.x(), cy - d.y()
                self.update()
            return
        self._hover_move(e.position().toPoint())

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.LeftButton or self._drag is None:
            return
        self.unsetCursor()
        self._drag = None
        if not self._moved:
            ci = self._hit(e.position().toPoint())
            if ci is not None:
                self._activate(ci)

    def mouseDoubleClickEvent(self, e):
        if self._hit(e.position().toPoint()) is None:
            self.set_zoom(self.z + 1, e.position())

    def wheelEvent(self, e):
        self._wheel_acc += e.angleDelta().y()
        while self._wheel_acc >= 120:
            self._wheel_acc -= 120
            self.set_zoom(self.z + 1, e.position())
        while self._wheel_acc <= -120:
            self._wheel_acc += 120
            self.set_zoom(self.z - 1, e.position())
        e.accept()

    def keyPressEvent(self, e):
        k = e.key()
        if k in (Qt.Key_Plus, Qt.Key_Equal):
            self.set_zoom(self.z + 1)
        elif k == Qt.Key_Minus:
            self.set_zoom(self.z - 1)
        elif k in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down):
            step = 120
            self.cx += {Qt.Key_Left: -step, Qt.Key_Right: step}.get(k, 0)
            self.cy += {Qt.Key_Up: -step, Qt.Key_Down: step}.get(k, 0)
            self._hover_cancel()
            self.update()
        else:
            super().keyPressEvent(e)

    def leaveEvent(self, e):
        self._hover_cancel()
        super().leaveEvent(e)

    def resizeEvent(self, e):
        self._hover_cancel()
        super().resizeEvent(e)

    def _activate(self, ci):
        _wx, _wy, idxs = self.clusters[ci]
        paths = [self.photos[i][0] for i in idxs]
        pts = [(self.photos[i][1], self.photos[i][2]) for i in idxs]
        spread = max(max(a for a, _ in pts) - min(a for a, _ in pts),
                     max(b for _, b in pts) - min(b for _, b in pts))
        if len(paths) == 1 or self.z >= MAX_Z or spread < 1e-5:
            self._hover_cancel()
            self.photoActivated.emit(paths, 0)
        else:
            old = self.z
            self.fit_points(pts, max_z=MAX_Z)
            if self.z <= old:            # 拡大できないときは写真を開く
                self.photoActivated.emit(paths, 0)

    # --- ポンと大きくする ---
    def _hover_move(self, pos):
        ci = self._hit(pos)
        key = None if ci is None else (self.z, ci)
        if key == self._hover_cluster:
            return
        self._hover_cluster = key
        self.popup.dismiss()
        if key is None:
            self._hover_timer.stop()
            self.unsetCursor()
        else:
            self.setCursor(Qt.PointingHandCursor)
            self._hover_timer.start()

    def _hover_cancel(self):
        self._hover_timer.stop()
        self._hover_cluster = None
        self._hover_info = None
        self.popup.dismiss()

    def _compose(self, pm, date, count):
        """大きくした写真の下に、撮影日時と枚数を書き込む"""
        if pm.isNull():
            return pm
        out = QPixmap(pm)
        p = QPainter(out)
        p.setRenderHint(QPainter.Antialiasing)
        k = max(out.width(), out.height()) / self.POP
        bar = int(26 * max(k, 0.4))
        p.fillRect(0, out.height() - bar, out.width(), bar, QColor(0, 0, 0, 150))
        f = QFont(self.font())
        f.setPixelSize(max(8, int(14 * max(k, 0.4))))
        p.setFont(f)
        p.setPen(Qt.white)
        txt = date or "撮影日時なし"
        if count > 1:
            txt += f"　（ほか {count - 1} 枚）"
        p.drawText(QRect(8, out.height() - bar, out.width() - 16, bar), Qt.AlignVCenter | Qt.AlignLeft, txt)
        p.end()
        return out

    def _show_hover(self):
        key = self._hover_cluster
        if key is None or key[0] != self.z or key[1] >= len(self.clusters):
            return
        rect = None
        for r, ci in self._marker_rects:
            if ci == key[1]:
                rect = r.adjusted(3, 10, -10, -3)
        if rect is None:
            return
        _wx, _wy, idxs = self.clusters[key[1]]
        path, _lat, _lon, dt = self.photos[idxs[0]]
        date = pretty_date(dt)
        self._hover_info = (path, date, len(idxs))
        pm = self.hover_cache.get(path)
        if pm is None:
            pm = self.thumbs.get(path)
            if path not in self.hover_pending:
                self.hover_pending.add(path)
                self.pool.start(ThumbTask(0, path, self.POP, self.hsig))
        if pm is None or pm.isNull():
            return
        w, h = pm.width(), pm.height()
        k = self.POP / max(w, h)
        target = QRect(0, 0, int(w * k), int(h * k))
        target.moveCenter(rect.center())
        area = self.rect().adjusted(6, 6, -6, -6)
        if target.left() < area.left():
            target.moveLeft(area.left())
        if target.right() > area.right():
            target.moveRight(area.right())
        if target.top() < area.top():
            target.moveTop(area.top())
        if target.bottom() > area.bottom():
            target.moveBottom(area.bottom())
        self.popup.pop(path, self._compose(pm, date, len(idxs)), rect, target)

    def _on_hover_img(self, _g, path, img):
        self.hover_pending.discard(path)
        if img.isNull():
            return
        pm = QPixmap.fromImage(img)
        self.hover_cache[path] = pm
        while len(self.hover_cache) > 40:
            self.hover_cache.popitem(last=False)
        if self._hover_info and self._hover_info[0] == path:
            _p, date, count = self._hover_info
            self.popup.update_pixmap(path, self._compose(pm, date, count))


class MapWindow(QMainWindow):
    """地図で見る窓"""
    MAX_FILES = 30000

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.settings = main.settings
        self.setWindowTitle(f"地図で見る - {APP_NAME}")
        self.resize(1100, 760)
        self.folder = None
        self.gen = 0
        self.task = None
        self.total = 0
        self.scan_pool = QThreadPool(self)
        self.scan_pool.setMaxThreadCount(1)
        self.gsig = GpsSignals()
        self.gsig.found.connect(self._on_found)
        self.gsig.done.connect(self._on_done)

        self.view = MapView()
        self.setCentralWidget(self.view)
        self.view.photoActivated.connect(self.main.open_viewer_paths)

        S = QStyle.StandardPixmap
        tb = QToolBar("地図")
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.addToolBar(tb)
        tb.addWidget(QLabel(" 地図の種類 "))
        self.src_combo = QComboBox()
        self.src_combo.addItems([s[0] for s in TILE_SOURCES])
        self.src_combo.setCurrentIndex(int(self.settings.value("map_source", 0)))
        self.src_combo.currentIndexChanged.connect(self._on_source)
        self.view.set_source(self.src_combo.currentIndex())
        tb.addWidget(self.src_combo)
        tb.addSeparator()
        a = QAction(theme_icon(["zoom-fit-best"], S.SP_TitleBarMaxButton), "全部の写真を表示", self)
        a.setShortcut(QKeySequence("0"))
        a.triggered.connect(self.view.fit_all)
        tb.addAction(a)
        a = QAction(theme_icon(["zoom-in"], S.SP_ArrowUp), "拡大", self)
        a.triggered.connect(lambda: self.view.set_zoom(self.view.z + 1))
        tb.addAction(a)
        a = QAction(theme_icon(["zoom-out"], S.SP_ArrowDown), "縮小", self)
        a.triggered.connect(lambda: self.view.set_zoom(self.view.z - 1))
        tb.addAction(a)
        tb.addSeparator()
        self.sub_check = QCheckBox("サブフォルダの写真も含める")
        self.sub_check.setChecked(self.settings.value("map_recursive", False, type=bool))
        self.sub_check.toggled.connect(self._on_recursive)
        tb.addWidget(self.sub_check)
        self.route_check = QCheckBox("撮影順にルートを描く")
        self.route_check.setChecked(self.settings.value("map_route", False, type=bool))
        self.view.show_route = self.route_check.isChecked()
        self.route_check.toggled.connect(self._on_route)
        tb.addWidget(self.route_check)
        tb.addSeparator()
        a = QAction(theme_icon(["document-save-as", "document-save"], S.SP_DialogSaveButton),
                    "ルートをGPXで保存", self)
        a.triggered.connect(self.save_gpx)
        tb.addAction(a)
        tb.addSeparator()
        self.filter_check = QCheckBox("地図に見えている写真だけ一覧に出す")
        self.filter_check.toggled.connect(self._on_filter)
        tb.addWidget(self.filter_check)
        tb.addSeparator()
        a = QAction(theme_icon(["view-refresh"], S.SP_BrowserReload), "読み直す", self)
        a.triggered.connect(lambda: (self.view.reload_tiles(), self.load_folder(self.folder, force=True)))
        tb.addAction(a)
        a = QAction("閉じる", self)
        a.setShortcut(QKeySequence("Esc"))
        a.triggered.connect(self.close)
        self.addAction(a)

        self.status = QLabel()
        self.statusBar().addWidget(self.status, 1)
        self.statusBar().addPermanentWidget(QLabel("ドラッグで移動・ホイールで拡大縮小・写真をクリックで表示　"))
        self._filter_timer = QTimer(self, singleShot=True, interval=350, timeout=self._push_filter)
        self.view.viewChanged.connect(lambda: self.filter_check.isChecked() and self._filter_timer.start())

        geo = self.settings.value("map_geometry")
        if geo is not None:
            self.restoreGeometry(geo)

    def save_gpx(self):
        pts = self.view._route_points()
        if len(pts) < 2:
            QMessageBox.information(self, "ルートをGPXで保存",
                                    "撮影日時と位置情報のある写真が2枚以上ないと、ルートを作れません。")
            return
        name = os.path.basename(self.folder.rstrip("/")) or "route"
        default = os.path.join(self.folder, f"{name}_ルート.gpx")
        fn, _ = QFileDialog.getSaveFileName(self, "ルートをGPXで保存", default, "GPX ファイル (*.gpx)")
        if not fn:
            return
        if not fn.lower().endswith(".gpx"):
            fn += ".gpx"
        try:
            with open(fn, "w", encoding="utf-8") as f:
                f.write(route_to_gpx(pts, name))
        except OSError as e:
            QMessageBox.warning(self, "ルートをGPXで保存", f"保存できませんでした：\n{e}")
            return
        days = len({t[3][:10] for t in pts})
        self.statusBar().showMessage(f"{len(pts)} 地点・{days} 日分のルートを {os.path.basename(fn)} に保存しました", 8000)

    def _on_route(self, on):
        self.settings.setValue("map_route", on)
        self.view.show_route = on
        self.view.update()

    def _on_filter(self, on):
        if on:
            self._push_filter()
        else:
            self.main.set_map_filter(None)

    def _push_filter(self):
        if self.filter_check.isChecked() and self.isVisible():
            self.main.set_map_filter(self.view.visible_paths())

    def _on_source(self, i):
        self.settings.setValue("map_source", i)
        self.view.set_source(i)

    def _on_recursive(self, on):
        self.settings.setValue("map_recursive", on)
        self.load_folder(self.folder, force=True)

    def _collect(self, folder):
        paths = []
        if self.sub_check.isChecked():
            for root, dirs, files in os.walk(folder):
                dirs[:] = sorted(d for d in dirs if not d.startswith("."))
                for f in sorted(files, key=natural_key):
                    if not f.startswith(".") and is_media(f):
                        paths.append(os.path.join(root, f))
                        if len(paths) >= self.MAX_FILES:
                            return paths
        else:
            try:
                with os.scandir(folder) as it:
                    for e in it:
                        if e.is_file() and not e.name.startswith(".") and is_media(e.name):
                            paths.append(e.path)
            except OSError:
                pass
        return paths

    def load_folder(self, folder, force=False):
        if not folder:
            return
        if folder == self.folder and not force:
            return
        self.folder = folder
        self.setWindowTitle(f"地図で見る：{os.path.basename(folder) or folder} - {APP_NAME}")
        self.gen += 1
        if self.task is not None:
            self.task.cancelled = True
        self.view.clear_photos()
        self.view.message = ""
        if not HAS_PIL:
            self.view.message = "位置情報を読むには python3-pil が必要です"
            self.status.setText("")
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            paths = self._collect(folder)
        finally:
            QApplication.restoreOverrideCursor()
        self.total = len(paths)
        self._fitted = False
        self.status.setText(f"位置情報を読み取り中… 0 / {self.total} 枚")
        self.task = GpsScanTask(self.gen, paths, self.gsig)
        self.task.setAutoDelete(False)
        self.scan_pool.start(self.task)

    def _on_found(self, gen, items, scanned):
        if gen != self.gen:
            return
        if items:
            self.view.add_photos(items)
            if not self._fitted:       # 最初に見つかった写真のあたりを先に見せる
                self.view.fit_all()
                self._fitted = True
        self.status.setText(f"位置情報を読み取り中… {scanned} / {self.total} 枚"
                            f"（位置情報あり {len(self.view.photos)} 枚）")

    def _on_done(self, gen, total):
        if gen != self.gen:
            return
        n = len(self.view.photos)
        self.view.fit_all()
        if n == 0:
            self.view.message = ("このフォルダには写真がありません" if total == 0
                                 else "このフォルダには位置情報付きの写真がありません")
            self.view.update()
        self.status.setText(f"位置情報のある写真 {n} 枚 ／ 全部で {total} 枚")
        self.view.set_selected(self.main.selected_paths())
        if self.filter_check.isChecked():
            self._push_filter()

    def closeEvent(self, e):
        self.settings.setValue("map_geometry", self.saveGeometry())
        if self.filter_check.isChecked():
            self.filter_check.setChecked(False)      # 一覧の絞り込みを元に戻す
        if self.task is not None:
            self.task.cancelled = True
        self.view._hover_cancel()
        super().closeEvent(e)


# ----------------------------------------------------------------------
# 2枚並べて見比べる
# ----------------------------------------------------------------------
class ComparePanel(QWidget):
    def __init__(self, owner, side):
        super().__init__()
        self.owner, self.side, self.path = owner, side, None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        self.view = ImageView()
        lay.addWidget(self.view, 1)
        self.label = QLabel()
        self.label.setTextFormat(Qt.RichText)
        self.label.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.label)
        row = QHBoxLayout()
        row.addStretch(1)
        self.fav_btn = QPushButton("★ お気に入り")
        self.fav_btn.setCheckable(True)
        self.fav_btn.clicked.connect(self.toggle_fav)
        row.addWidget(self.fav_btn)
        self.trash_btn = QPushButton(theme_icon(["user-trash"], QStyle.SP_TrashIcon), "こちらをゴミ箱へ")
        self.trash_btn.clicked.connect(self.trash)
        row.addWidget(self.trash_btn)
        row.addStretch(1)
        lay.addLayout(row)

    def set_path(self, path):
        self.path = path
        img, _err = load_image(path)
        self.view.set_image(img)
        info = dict(basic_info(path))
        rows, _pos = read_exif(path)
        taken = dict(rows).get("撮影日時", "")
        self.label.setText(f"<b>{os.path.basename(path)}</b><br>{info.get('画素数', '')}　"
                           f"{info.get('ファイルサイズ', '').split('（')[0]}<br>{taken}")
        self.fav_btn.setChecked(FAV.has(path))
        self.fav_btn.setEnabled(True)
        self.trash_btn.setEnabled(True)

    def toggle_fav(self):
        if self.path:
            FAV.set([self.path], self.fav_btn.isChecked())
            self.owner.main._on_fav_changed(self.path)

    def trash(self):
        if not self.path:
            return
        if QMessageBox.question(self, "ゴミ箱へ移動", f"「{os.path.basename(self.path)}」をゴミ箱へ移動しますか？",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes) != QMessageBox.Yes:
            return
        if move_to_trash(self.path):
            self.owner.main._remove_path(self.path)
            self.label.setText(f"<span style='color:gray'>「{os.path.basename(self.path)}」は"
                               "ゴミ箱へ移動しました</span>")
            self.view.set_image(None)
            self.path = None
            self.fav_btn.setEnabled(False)
            self.trash_btn.setEnabled(False)
        else:
            QMessageBox.warning(self, "失敗", "ゴミ箱へ移動できませんでした。")


class CompareWindow(QMainWindow):
    def __init__(self, main):
        super().__init__()
        self.main = main
        self.setWindowTitle(f"2枚並べて見比べる - {APP_NAME}")
        self.resize(1300, 800)
        self._syncing = False
        S = QStyle.StandardPixmap
        tb = QToolBar("見比べ")
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        self.addToolBar(tb)

        def act(text, keys, slot, icon):
            a = QAction(icon, text, self)
            a.setShortcuts([QKeySequence(k) for k in keys])
            a.triggered.connect(slot)
            tb.addAction(a)
            self.addAction(a)
            return a
        act("全体", ["0"], lambda: [p.view.fit() for p in self.panels],
            theme_icon(["zoom-fit-best"], S.SP_TitleBarMaxButton))
        act("等倍", ["1"], self._actual, theme_icon(["zoom-original"], S.SP_TitleBarNormalButton))
        act("拡大", ["+", "="], lambda: self.panels[0].view.zoom(1.25), theme_icon(["zoom-in"], S.SP_ArrowUp))
        act("縮小", ["-"], lambda: self.panels[0].view.zoom(0.8), theme_icon(["zoom-out"], S.SP_ArrowDown))
        act("左右を入れ替え", ["X"], self.swap, theme_icon(["object-flip-horizontal"], S.SP_BrowserReload))
        tb.addSeparator()
        self.link = QCheckBox("拡大と位置を連動する")
        self.link.setChecked(True)
        tb.addWidget(self.link)
        a = QAction("閉じる", self)
        a.setShortcut(QKeySequence("Esc"))
        a.triggered.connect(self.close)
        self.addAction(a)

        central = QWidget()
        lay = QHBoxLayout(central)
        lay.setContentsMargins(4, 4, 4, 4)
        self.panels = [ComparePanel(self, 0), ComparePanel(self, 1)]
        for i, pn in enumerate(self.panels):
            lay.addWidget(pn, 1)
            pn.view.viewMoved.connect(lambda i=i: self._sync(i))
            pn.view.zoomChanged.connect(lambda *_, i=i: self._sync(i))
        self.setCentralWidget(central)
        self.statusBar().showMessage("ホイールで拡大、ドラッグで移動すると、もう片方も同じ場所を見せます")

    def set_pair(self, a, b):
        for pn, p in zip(self.panels, (a, b)):
            pn.set_path(p)
        QTimer.singleShot(0, lambda: [pn.view.fit() for pn in self.panels])

    def swap(self):
        a, b = self.panels[0].path, self.panels[1].path
        if a and b:
            self.set_pair(b, a)

    def _actual(self):
        self.panels[0].view.actual_size()
        self._sync(0)

    def _sync(self, i):
        if self._syncing or not self.link.isChecked():
            return
        src, dst = self.panels[i].view, self.panels[1 - i].view
        ws, hs, _a = src._content()
        wd, hd, _b = dst._content()
        if not (ws and hs and wd and hd):
            return
        self._syncing = True
        try:
            rel = src._scale / max(1e-6, src.fit_scale())
            dst.set_scale(dst.fit_scale() * rel)
            c = src.mapToScene(src.viewport().rect().center())
            dst.centerOn(c.x() / ws * wd, c.y() / hs * hd)
        finally:
            self._syncing = False

    def resizeEvent(self, e):
        super().resizeEvent(e)
        for pn in self.panels:
            if pn.view._fit:
                pn.view.fit()


def find_tsumugi():
    """つむぎ窓（tsumugi-mado）の場所。入っていなければ None"""
    for n in ("tsumugi-mado", "tsumugimado"):
        p = shutil.which(n)
        if p:
            return p
    return None


# ----------------------------------------------------------------------
# チルトシフト（ミニチュア風）加工の窓
# ----------------------------------------------------------------------
class TiltPreview(QLabel):
    """プレビュー。クリック・ドラッグした所にピントを合わせる"""
    picked = Signal(float, float)

    def __init__(self):
        super().__init__()
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumSize(500, 380)
        self.setStyleSheet("QLabel{background:#202020}")
        self.setCursor(Qt.CrossCursor)
        self.img_rect = QRect()

    def set_image(self, pm):
        k = min(self.width() / pm.width(), self.height() / pm.height())
        shown = pm.scaled(int(pm.width() * k), int(pm.height() * k), Qt.KeepAspectRatio,
                          Qt.SmoothTransformation)
        self.img_rect = QRect(0, 0, shown.width(), shown.height())
        self.img_rect.moveCenter(self.rect().center())
        self.setPixmap(shown)

    def _emit(self, pos):
        r = self.img_rect
        if r.width() and r.height():
            x = min(1.0, max(0.0, (pos.x() - r.left()) / r.width()))
            y = min(1.0, max(0.0, (pos.y() - r.top()) / r.height()))
            self.picked.emit(x, y)

    def mousePressEvent(self, e):
        self._emit(e.position().toPoint())

    def mouseMoveEvent(self, e):
        if e.buttons() & Qt.LeftButton:
            self._emit(e.position().toPoint())


class TiltShiftDialog(QDialog):
    SLIDERS = [  # キー, 見出し, 最小, 最大
        ("band", "ピントの幅", 2, 60),
        ("trans", "ぼけ方のなめらかさ", 2, 60),
        ("blur", "ぼかしの強さ", 0, 100),
        ("angle", "帯の角度", -90, 90),
        ("sat", "鮮やかさ", 50, 220),
        ("con", "コントラスト", 70, 160),
        ("bri", "明るさ", 70, 140),
    ]

    def __init__(self, main, path):
        super().__init__(main)
        self.main, self.path = main, path
        self.setWindowTitle(f"ミニチュア風に加工（チルトシフト）：{os.path.basename(path)}")
        self.resize(1250, 780)
        self._open_source(path)
        saved = main.settings.value("tilt_params", "")
        try:
            self.prm = dict(TILT_DEFAULTS, **json.loads(saved)) if saved else dict(TILT_DEFAULTS)
        except Exception:
            self.prm = dict(TILT_DEFAULTS)
        self._result = None

        lay = QHBoxLayout(self)
        left = QVBoxLayout()
        self.preview = TiltPreview()
        self.preview.picked.connect(self._on_pick)
        left.addWidget(self.preview, 1)
        tip = QLabel(f"{self.WHAT}をクリック（ドラッグ）すると、そこにピントが合います")
        tip.setStyleSheet("color:gray")
        left.addWidget(tip)
        lay.addLayout(left, 1)

        right = QVBoxLayout()
        self.sliders = {}
        for key, label, lo, hi in self.SLIDERS:
            row = QHBoxLayout()
            name = QLabel(label)
            name.setMinimumWidth(130)
            row.addWidget(name)
            sl = QSlider(Qt.Horizontal)
            sl.setRange(lo, hi)
            sl.setValue(int(self.prm[key]))
            sl.setMinimumWidth(180)
            val = QLabel()
            val.setMinimumWidth(48)
            sl.valueChanged.connect(lambda v, k=key, lab=val: self._on_slider(k, v, lab))
            self._set_val_label(key, sl.value(), val)
            row.addWidget(sl, 1)
            row.addWidget(val)
            right.addLayout(row)
            self.sliders[key] = (sl, val)
        self.show_band = QCheckBox("ピントの範囲を線で表示")
        self.show_band.setChecked(True)
        self.show_band.toggled.connect(lambda *_: self._show())
        right.addWidget(self.show_band)
        row = QHBoxLayout()
        self.orig_btn = QPushButton(f"元の{self.WHAT}（押している間）")
        self.orig_btn.pressed.connect(lambda: self._show(original=True))
        self.orig_btn.released.connect(lambda: self._show())
        row.addWidget(self.orig_btn)
        reset = QPushButton("おすすめに戻す")
        reset.clicked.connect(self.reset)
        row.addWidget(reset)
        right.addLayout(row)
        self._add_extra(right)
        right.addStretch(1)
        self.save_btn = QPushButton(theme_icon(["document-save"], QStyle.SP_DialogSaveButton),
                                    f"保存（元の{self.WHAT}はそのまま）")
        self.save_btn.setDefault(True)
        self.save_btn.clicked.connect(self.save)
        right.addWidget(self.save_btn)
        close = QPushButton("閉じる")
        close.clicked.connect(self.reject)
        right.addWidget(close)
        lay.addLayout(right)

        self._timer = QTimer(self, singleShot=True, interval=120, timeout=self._render)
        QTimer.singleShot(0, self._render)

    WHAT = "写真"

    def _open_source(self, path):
        self.full, self.icc, self.exif = open_for_edit(path)
        if self.full is None:
            raise ValueError("この写真は開けませんでした")
        w, h = self.full.size
        k = min(1.0, 1100 / max(w, h))
        self.small = self.full.resize((max(1, int(w * k)), max(1, int(h * k))), Image.Resampling.LANCZOS)

    def _add_extra(self, lay):
        pass

    def _set_val_label(self, key, v, lab):
        lab.setText(f"{v}°" if key == "angle" else (f"{v}%" if key in ("sat", "con", "bri") else str(v)))

    def _on_slider(self, key, v, lab):
        self.prm[key] = v
        self._set_val_label(key, v, lab)
        self._timer.start()

    def _on_pick(self, x, y):
        self.prm["cx"], self.prm["cy"] = x, y
        self._timer.start()

    def reset(self):
        self.prm = dict(TILT_DEFAULTS)
        for key, (sl, lab) in self.sliders.items():
            sl.blockSignals(True)
            sl.setValue(int(self.prm[key]))
            sl.blockSignals(False)
            self._set_val_label(key, sl.value(), lab)
        self._render()

    def _render(self):
        out = tilt_shift(self.small, self.prm)
        self._result = QPixmap.fromImage(QImage(out.tobytes(), out.width, out.height, out.width * 3,
                                                QImage.Format_RGB888).copy())
        self._show()

    def _show(self, original=False):
        if original:
            s = self.small
            pm = QPixmap.fromImage(QImage(s.tobytes(), s.width, s.height, s.width * 3,
                                          QImage.Format_RGB888).copy())
            self.preview.set_image(pm)
            return
        if self._result is None:
            return
        pm = QPixmap(self._result)
        if self.show_band.isChecked():     # ピントの帯を点線で見せる
            p = QPainter(pm)
            p.setRenderHint(QPainter.Antialiasing)
            w, h = pm.width(), pm.height()
            cx, cy = self.prm["cx"] * w, self.prm["cy"] * h
            a = math.radians(-self.prm["angle"])
            ux, uy = math.cos(a), math.sin(a)        # 帯の向き
            nx, ny = -uy, ux                          # 帯に直角の向き
            L = math.hypot(w, h)
            half = self.prm["band"] / 100 * h / 2
            for off, style in ((half, Qt.DashLine), (-half, Qt.DashLine)):
                p.setPen(QPen(QColor(255, 255, 255, 200), 1.5, style))
                bx, by = cx + nx * off, cy + ny * off
                p.drawLine(QPointF(bx - ux * L, by - uy * L), QPointF(bx + ux * L, by + uy * L))
            p.setPen(QPen(QColor(255, 210, 0), 2))
            p.drawEllipse(QPointF(cx, cy), 6, 6)
            p.end()
        self.preview.set_image(pm)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        QTimer.singleShot(0, self._show)

    def save(self):
        base = os.path.splitext(os.path.basename(self.path))[0]
        target = unique_path(os.path.dirname(self.path), f"{base}_ミニチュア.jpg")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            out = tilt_shift(self.full, self.prm)
            kw = {"quality": 93}
            if self.icc:
                kw["icc_profile"] = self.icc
            if self.exif:
                ex = self.exif
                for ifd in (0x8769, 0x8825, 0xA005):
                    try:
                        ex.get_ifd(ifd)
                    except Exception:
                        pass
                ex[0x0112] = 1      # 向きは直してあるので「そのまま」にする
                kw["exif"] = ex.tobytes()
            out.save(target, "JPEG", **kw)
        except Exception as e:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "保存", f"保存できませんでした：\n{e}")
            return
        QApplication.restoreOverrideCursor()
        self.main.settings.setValue("tilt_params", json.dumps(self.prm))
        self.main.after_tilt_saved(target)
        QMessageBox.information(self, "保存", f"「{os.path.basename(target)}」として保存しました。\n"
                                "元の写真はそのままです。")


class VideoTiltDialog(TiltShiftDialog):
    """動画のミニチュア風。速くしてコマを減らすと、ストップモーションアニメのようになる"""
    WHAT = "動画"

    def _open_source(self, path):
        meta = video_meta(path)
        self.duration = float(meta.get("duration") or 0)
        self.pos = min(1.0, self.duration * 0.1)
        self.start, self.end = 0.0, self.duration
        self.icc = self.exif = None
        self.small = video_frame_at(path, self.pos, 1100)
        if self.small is None:
            raise ValueError("この動画は開けませんでした")
        self.full = self.small
        self.vw = meta.get("width") or self.small.width
        self.vh = meta.get("height") or self.small.height
        self.has_audio = video_has_audio(path)
        saved = self.main.settings.value("tilt_video", "")
        try:
            self.vopt = dict(VIDEO_TILT_DEFAULTS, **json.loads(saved)) if saved else dict(VIDEO_TILT_DEFAULTS)
        except Exception:
            self.vopt = dict(VIDEO_TILT_DEFAULTS)
        self._frame_timer = QTimer(self, singleShot=True, interval=150, timeout=self._load_frame)
        self.proc = None

    def _add_extra(self, lay):
        box = QGroupBox("動画")
        v = QVBoxLayout(box)
        # 見るコマの位置と、使う所（はじめ・おわり）
        row = QHBoxLayout()
        row.addWidget(QLabel("見る所"))
        self.pos_slider = QSlider(Qt.Horizontal)
        self.pos_slider.setRange(0, 1000)
        if self.duration:
            self.pos_slider.setValue(int(self.pos / self.duration * 1000))
        self.pos_slider.valueChanged.connect(self._on_pos)
        row.addWidget(self.pos_slider, 1)
        self.pos_label = QLabel()
        self.pos_label.setMinimumWidth(48)
        row.addWidget(self.pos_label)
        v.addLayout(row)
        row = QHBoxLayout()
        b1 = QPushButton("ここから使う")
        b1.clicked.connect(self._set_start)
        b2 = QPushButton("ここまで使う")
        b2.clicked.connect(self._set_end)
        b3 = QPushButton("全部使う")
        b3.clicked.connect(self._use_all)
        for b in (b1, b2, b3):
            row.addWidget(b)
        v.addLayout(row)
        self.range_label = QLabel()
        self.range_label.setWordWrap(True)
        v.addWidget(self.range_label)
        # 速さ
        row = QHBoxLayout()
        name = QLabel("速さ")
        name.setMinimumWidth(60)
        row.addWidget(name)
        self.speed_slider = QSlider(Qt.Horizontal)
        self.speed_slider.setRange(2, 16)          # 0.5 倍きざみで 1〜8 倍
        self.speed_slider.setValue(int(round(float(self.vopt["speed"]) * 2)))
        self.speed_slider.valueChanged.connect(self._on_speed)
        row.addWidget(self.speed_slider, 1)
        self.speed_label = QLabel()
        self.speed_label.setMinimumWidth(48)
        row.addWidget(self.speed_label)
        v.addLayout(row)
        # コマの数
        row = QHBoxLayout()
        name = QLabel("動き方")
        name.setMinimumWidth(60)
        row.addWidget(name)
        self.fps_combo = QComboBox()
        for label, fps in VIDEO_FPS_MODES:
            self.fps_combo.addItem(label, fps)
        i = self.fps_combo.findData(int(self.vopt["fps"]))
        self.fps_combo.setCurrentIndex(max(0, i))
        self.fps_combo.currentIndexChanged.connect(lambda *_: self._update_range())
        row.addWidget(self.fps_combo, 1)
        v.addLayout(row)
        # 大きさ
        row = QHBoxLayout()
        name = QLabel("大きさ")
        name.setMinimumWidth(60)
        row.addWidget(name)
        self.size_combo = QComboBox()
        for label, size in VIDEO_SIZES:
            self.size_combo.addItem(label, size)
        i = self.size_combo.findData(int(self.vopt["size"]))
        self.size_combo.setCurrentIndex(max(0, i))
        row.addWidget(self.size_combo, 1)
        v.addLayout(row)
        self.audio_check = QCheckBox("音も入れる（速さに合わせて早口になります）")
        self.audio_check.setChecked(bool(self.vopt["audio"]) and self.has_audio)
        self.audio_check.setEnabled(self.has_audio)
        if not self.has_audio:
            self.audio_check.setText("音も入れる（この動画には音がありません）")
        v.addWidget(self.audio_check)
        tip = QLabel("コツ：高い所から見下ろして、動かさずに撮った動画がよく合います。"
                     "3倍くらいの速さで、人や車がおもちゃのように動きます。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:gray")
        v.addWidget(tip)
        lay.addWidget(box)
        self._on_speed(self.speed_slider.value())
        self._update_pos_label()

    # --- 位置・範囲 ---
    def _on_pos(self, v):
        self.pos = self.duration * v / 1000
        self._update_pos_label()
        self._frame_timer.start()

    def _update_pos_label(self):
        self.pos_label.setText(fmt_duration(self.pos))

    def _load_frame(self):
        img = video_frame_at(self.path, min(self.pos, max(0.0, self.duration - 0.05)), 1100)
        if img is not None:
            self.small = self.full = img
            self._render()

    def _set_start(self):
        self.start = min(self.pos, max(0.0, self.end - 0.5))
        self._update_range()

    def _set_end(self):
        self.end = max(self.pos, min(self.duration, self.start + 0.5))
        self._update_range()

    def _use_all(self):
        self.start, self.end = 0.0, self.duration
        self._update_range()

    def _on_speed(self, v):
        self.speed_label.setText(f"{v / 2:g}倍")
        self._update_range()

    def _update_range(self):
        speed = self.speed_slider.value() / 2
        used = max(0.0, self.end - self.start)
        out = used / speed
        self.range_label.setText(f"使う所：{fmt_duration(self.start)}〜{fmt_duration(self.end)}"
                                 f"（{used:.0f}秒）→ 仕上がり 約{out:.0f}秒")

    def _options(self):
        return {"speed": self.speed_slider.value() / 2, "fps": self.fps_combo.currentData(),
                "size": self.size_combo.currentData(), "audio": self.audio_check.isChecked()}

    # --- 保存（ffmpeg で書き出す） ---
    def save(self):
        if self.proc is not None:
            return
        import tempfile
        opt = self._options()
        base = os.path.splitext(os.path.basename(self.path))[0]
        self.target = unique_path(os.path.dirname(self.path), f"{base}_ミニチュア.mp4")
        self.tmpdir = tempfile.mkdtemp(prefix="nagamemado-")
        try:
            args, self.out_len = video_tilt_args(
                self.path, self.target, self.prm, opt, self.vw, self.vh, self.start, self.end,
                self.tmpdir, opt["audio"] and self.has_audio)
        except Exception as e:
            shutil.rmtree(self.tmpdir, ignore_errors=True)
            QMessageBox.warning(self, "保存", f"準備できませんでした：\n{e}")
            return
        self.main.settings.setValue("tilt_params", json.dumps(self.prm))
        self.main.settings.setValue("tilt_video", json.dumps(opt))
        self.progress = QProgressDialog("ミニチュア風の動画を作っています…", "やめる", 0, 1000, self)
        self.progress.setWindowTitle("動画を保存")
        self.progress.setWindowModality(Qt.WindowModal)
        self.progress.setMinimumDuration(0)
        self.progress.setValue(0)
        self.progress.canceled.connect(self._cancel)
        self._err = b""
        self._cancelled = False
        self._buf = b""
        self.proc = QProcess(self)
        self.proc.readyReadStandardOutput.connect(self._on_out)
        self.proc.readyReadStandardError.connect(
            lambda: setattr(self, "_err", (self._err + bytes(self.proc.readAllStandardError()))[-4000:]))
        self.proc.finished.connect(self._on_finished)
        self.save_btn.setEnabled(False)
        self.proc.start(FFMPEG, args)

    def _on_out(self):
        self._buf += bytes(self.proc.readAllStandardOutput())
        *lines, self._buf = self._buf.split(b"\n")
        for ln in lines:
            if ln.startswith(b"out_time_us=") or ln.startswith(b"out_time_ms="):
                try:
                    t = int(ln.split(b"=", 1)[1]) / 1e6
                except ValueError:
                    continue
                if self.out_len > 0:
                    self.progress.setValue(min(999, int(t / self.out_len * 1000)))

    def _cancel(self):
        if self.proc is not None:
            self._cancelled = True
            self.proc.kill()

    def _on_finished(self, code, _status):
        self.proc = None
        self.save_btn.setEnabled(True)
        shutil.rmtree(self.tmpdir, ignore_errors=True)
        self.progress.canceled.disconnect(self._cancel)
        self.progress.close()
        ok = code == 0 and not self._cancelled and os.path.exists(self.target) \
            and os.path.getsize(self.target) > 0
        if not ok:
            try:
                os.remove(self.target)
            except OSError:
                pass
            if not self._cancelled:
                msg = self._err.decode("utf-8", "ignore").strip()[-600:]
                QMessageBox.warning(self, "保存", f"動画を作れませんでした。\n\n{msg}")
            return
        self.main.after_tilt_saved(self.target)
        QMessageBox.information(self, "保存", f"「{os.path.basename(self.target)}」として保存しました。\n"
                                "元の動画はそのままです。")

    def reject(self):
        if self.proc is not None:
            self._cancel()
            self.proc.waitForFinished(3000)
        super().reject()


# ----------------------------------------------------------------------
# 何枚かを1枚にまとめて書き出す（L判・2L判・はがき・A4）
# ----------------------------------------------------------------------
PAPERS = [("L判（89×127mm）", 89, 127), ("2L判（127×178mm）", 127, 178),
          ("はがき（100×148mm）", 100, 148), ("A4（210×297mm）", 210, 297)]
SHEET_DPI = 300
SHEET_MAX = 12


def choose_grid(n, pw, ph, aspect):
    """n 枚を pw×ph の紙に並べるときの (列, 行) と、そのよさ（小さいほどよい）"""
    best = None
    for c in range(1, n + 1):
        r = math.ceil(n / c)
        if (c - 1) * r >= n:          # 1列減らしても入るなら無駄
            continue
        cell = (pw / c) / (ph / r)
        score = (c * r - n) * 0.6 + abs(math.log(cell / aspect))
        if best is None or score < best[2]:
            best = (c, r, score)
    return best


def render_sheet(images, dates, opt, scale=1.0):
    """QImage を並べた1枚の QImage を作る。opt: paper, orient, fill, gap, date, bg"""
    _name, mw, mh = PAPERS[opt["paper"]]
    n = len(images)
    aspect = sum(i.width() / max(1, i.height()) for i in images) / max(1, n)
    cands = []
    for w_mm, h_mm in ((mw, mh), (mh, mw)):
        if opt["orient"] == "縦" and w_mm > h_mm or opt["orient"] == "横" and w_mm < h_mm:
            continue
        g = choose_grid(n, w_mm, h_mm, aspect)
        cands.append((g[2], w_mm, h_mm, g[0], g[1]))
    _s, w_mm, h_mm, cols, rows = min(cands)
    px = SHEET_DPI / 25.4 * scale
    W, H = int(w_mm * px), int(h_mm * px)
    gap = opt["gap"] * px
    sheet = QImage(W, H, QImage.Format_RGB32)
    sheet.fill(QColor(opt["bg"]))
    p = QPainter(sheet)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    p.setRenderHint(QPainter.Antialiasing)
    cw, ch = (W - gap * (cols + 1)) / cols, (H - gap * (rows + 1)) / rows
    font = QFont()
    font.setPixelSize(max(8, int(min(cw, ch) * 0.06)))
    font.setBold(True)
    p.setFont(font)
    for i, img in enumerate(images):
        r, c = divmod(i, cols)
        # 最後の行が余るときは真ん中に寄せる
        in_row = n - r * cols if r == rows - 1 else cols
        off = (cols - in_row) * (cw + gap) / 2
        cell = QRectF(gap + c * (cw + gap) + off, gap + r * (ch + gap), cw, ch)
        iw, ih = img.width(), img.height()
        if opt["fill"]:          # 切り抜いて枠いっぱい
            k = max(cw / iw, ch / ih)
            sw, sh = cw / k, ch / k
            src = QRectF((iw - sw) / 2, (ih - sh) / 2, sw, sh)
            p.drawImage(cell, img, src)
            shown = cell
        else:                    # 写真全体を入れる
            k = min(cw / iw, ch / ih)
            shown = QRectF(0, 0, iw * k, ih * k)
            shown.moveCenter(cell.center())
            p.drawImage(shown, img, QRectF(0, 0, iw, ih))
        if opt["date"] and dates[i]:
            m = font.pixelSize() * 0.5
            tr = shown.adjusted(m, m, -m, -m)
            path = QPainterPath()
            fm = p.fontMetrics()
            x = tr.right() - fm.horizontalAdvance(dates[i])
            y = tr.bottom() - fm.descent()
            path.addText(QPointF(x, y), font, dates[i])
            p.strokePath(path, QPen(QColor(0, 0, 0, 170), max(2, font.pixelSize() / 7)))
            p.fillPath(path, QColor(255, 190, 60))
    p.end()
    return sheet, (w_mm, h_mm, cols, rows)


class SheetDialog(QDialog):
    def __init__(self, main, paths):
        super().__init__(main)
        self.main = main
        self.paths = paths[:SHEET_MAX]
        self.setWindowTitle(f"{len(self.paths)} 枚を1枚にまとめる")
        self.resize(1150, 760)
        st = main.settings
        self.small, self.dates = [], []
        for pth in self.paths:
            img, _e = load_image(pth)
            if img.isNull():
                continue
            self.small.append(img.scaled(700, 700, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            t = read_taken(pth)
            self.dates.append(f"{t[0:4]}/{t[5:7]}/{t[8:10]}" if t else "")
        if not self.small:
            raise ValueError("写真を開けませんでした")

        lay = QHBoxLayout(self)
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setStyleSheet("QLabel{background:#3a3a3a}")
        self.preview.setMinimumSize(560, 520)
        lay.addWidget(self.preview, 1)
        right = QVBoxLayout()

        def combo(label, items, key, default):
            right.addWidget(QLabel(label))
            cb = QComboBox()
            cb.addItems(items)
            cb.setCurrentIndex(int(st.value(key, default)))
            cb.currentIndexChanged.connect(lambda i: (st.setValue(key, i), self._render()))
            right.addWidget(cb)
            return cb
        self.c_paper = combo("用紙", [t for t, _w, _h in PAPERS], "sheet_paper", 0)
        self.c_orient = combo("向き", ["おまかせ", "縦", "横"], "sheet_orient", 0)
        self.c_fill = combo("並べ方", ["切り抜いて枠いっぱい", "写真全体を入れる（余白あり）"], "sheet_fill", 0)
        self.c_gap = combo("すき間", ["なし", "細い（1mm）", "ふつう（3mm）", "広い（6mm）"], "sheet_gap", 2)
        self.c_bg = combo("背景の色", ["白", "黒"], "sheet_bg", 0)
        self.c_date = QCheckBox("撮影日を入れる")
        self.c_date.setChecked(st.value("sheet_date", True, type=bool))
        self.c_date.toggled.connect(lambda on: (st.setValue("sheet_date", on), self._render()))
        right.addWidget(self.c_date)
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setStyleSheet("color:#666")
        right.addWidget(self.info)
        right.addStretch(1)
        save = QPushButton(theme_icon(["document-save"], QStyle.SP_DialogSaveButton), "保存（300dpi の JPEG）")
        save.setDefault(True)
        save.clicked.connect(self.save)
        right.addWidget(save)
        close = QPushButton("閉じる")
        close.clicked.connect(self.reject)
        right.addWidget(close)
        lay.addLayout(right)
        if len(paths) > SHEET_MAX:
            self.info.setText(f"1枚にまとめられるのは {SHEET_MAX} 枚までなので、最初の {SHEET_MAX} 枚を使います。")
        QTimer.singleShot(0, self._render)

    def opt(self):
        return {"paper": self.c_paper.currentIndex(),
                "orient": ["自動", "縦", "横"][self.c_orient.currentIndex()],
                "fill": self.c_fill.currentIndex() == 0,
                "gap": [0, 1, 3, 6][self.c_gap.currentIndex()],
                "date": self.c_date.isChecked(),
                "bg": ["white", "black"][self.c_bg.currentIndex()]}

    def _render(self):
        sheet, (w_mm, h_mm, cols, rows) = render_sheet(self.small, self.dates, self.opt(), scale=0.35)
        pm = QPixmap.fromImage(sheet).scaled(self.preview.size() * 0.95, Qt.KeepAspectRatio,
                                             Qt.SmoothTransformation)
        self.preview.setPixmap(pm)
        note = f"{w_mm}×{h_mm}mm に {cols}列×{rows}行で並べます。"
        if len(self.paths) > SHEET_MAX:
            note += f"\n（最初の {SHEET_MAX} 枚を使います）"
        self.info.setText(note + "\nコンビニのプリントでは、同じ用紙の大きさを選んで印刷してください。")

    def resizeEvent(self, e):
        super().resizeEvent(e)
        QTimer.singleShot(0, self._render)

    def save(self):
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            opt = self.opt()
            _n, mw, mh = PAPERS[opt["paper"]]
            # 保存用：コマの大きさに合わせて写真を読み直す（大きすぎる写真はほどよく縮める）
            cell_px = int(max(mw, mh) / 25.4 * SHEET_DPI)
            imgs = []
            for pth in self.paths:
                img, _e = load_image(pth)
                if not img.isNull():
                    imgs.append(img.scaled(cell_px, cell_px, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                                if max(img.width(), img.height()) > cell_px else img)
            sheet, _info = render_sheet(imgs, self.dates, opt, scale=1.0)
            dpm = int(SHEET_DPI / 0.0254)
            sheet.setDotsPerMeterX(dpm)
            sheet.setDotsPerMeterY(dpm)
            folder = os.path.dirname(self.paths[0])
            name = datetime.datetime.now().strftime("まとめ_%Y%m%d-%H%M%S.jpg")
            target = unique_path(folder, name)
            ok = sheet.save(target, "JPEG", 95)
        finally:
            QApplication.restoreOverrideCursor()
        if not ok:
            QMessageBox.warning(self, "保存", "保存できませんでした。")
            return
        self.main.after_tilt_saved(target)
        QMessageBox.information(self, "保存", f"「{os.path.basename(target)}」として保存しました。")


# ----------------------------------------------------------------------
# 位置情報を消して書き出す：設定の小窓
# ----------------------------------------------------------------------
class ExportDialog(QDialog):
    def __init__(self, parent, count, settings):
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("位置情報を消して書き出す")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"選んだ {count} 枚の写真から情報を消したコピーを作ります。\n"
                             "元の写真はそのまま残ります。"))
        box = QGroupBox("消す情報")
        bl = QVBoxLayout(box)
        self.r_gps = QRadioButton("撮影場所（位置情報）だけ消す　― 撮影日時やカメラ名は残る（おすすめ）")
        self.r_all = QRadioButton("撮影情報をすべて消す　― 日時・カメラ名なども消える")
        (self.r_all if settings.value("export_mode", "gps") == "all" else self.r_gps).setChecked(True)
        bl.addWidget(self.r_gps)
        bl.addWidget(self.r_all)
        lay.addWidget(box)
        row = QHBoxLayout()
        self.c_resize = QCheckBox("長い辺を")
        self.c_resize.setChecked(settings.value("export_resize", False, type=bool))
        self.size_combo = QComboBox()
        self.size_combo.addItems(["1280", "1600", "2048", "3000"])
        self.size_combo.setCurrentText(str(settings.value("export_size", "2048")))
        row.addWidget(self.c_resize)
        row.addWidget(self.size_combo)
        row.addWidget(QLabel("ピクセルに縮小する（SNSやメール向け）"))
        row.addStretch(1)
        lay.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(QLabel("書き出し先："))
        default = settings.value("export_dir", "") or os.path.join(
            QStandardPaths.writableLocation(QStandardPaths.PicturesLocation) or QDir.homePath(), "共有用")
        self.dest = QLineEdit(default)
        row.addWidget(self.dest, 1)
        b = QPushButton("選ぶ…")
        b.clicked.connect(self._choose)
        row.addWidget(b)
        lay.addLayout(row)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("書き出す")
        bb.button(QDialogButtonBox.Cancel).setText("やめる")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.resize(560, 10)

    def _choose(self):
        d = QFileDialog.getExistingDirectory(self, "書き出し先のフォルダ", self.dest.text())
        if d:
            self.dest.setText(d)

    def values(self):
        mode = "all" if self.r_all.isChecked() else "gps"
        size = int(self.size_combo.currentText()) if self.c_resize.isChecked() else 0
        dest = os.path.expanduser(self.dest.text().strip())
        self.settings.setValue("export_mode", mode)
        self.settings.setValue("export_resize", self.c_resize.isChecked())
        self.settings.setValue("export_size", self.size_combo.currentText())
        self.settings.setValue("export_dir", dest)
        return mode, size, dest


# ----------------------------------------------------------------------
# 似た写真・重複写真を探す
# ----------------------------------------------------------------------
class SimilarSignals(QObject):
    progress = Signal(int, int, int)
    done = Signal(int, list)        # 世代, [グループ: [(path, w, h, size, 同じファイルか)]]


class SimilarTask(QRunnable):
    def __init__(self, gen, paths, threshold, signals, cache):
        super().__init__()
        self.gen, self.paths, self.th, self.signals, self.cache = gen, paths, threshold, signals, cache
        self.cancelled = False

    def run(self):
        info = []        # (path, size, w, h, hash)
        n = len(self.paths)
        try:
            for i, p in enumerate(self.paths, 1):
                if self.cancelled:
                    return
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                key = (p, st.st_mtime)
                c = self.cache.get(key)
                if c is None:
                    r = QImageReader(p)
                    r.setAutoTransform(True)
                    sz = r.size()
                    w, h = sz.width(), sz.height()
                    try:
                        if r.transformation() & QImageIOHandler.Transformation.TransformationRotate90:
                            w, h = h, w
                    except Exception:
                        pass
                    c = (w, h, dhash(make_thumbnail(p, 256)))
                    self.cache[key] = c
                info.append((p, st.st_size, c[0], c[1], c[2]))
                if i % 10 == 0 or i == n:
                    self.signals.progress.emit(self.gen, i, n)

            # まったく同じファイル（大きさが同じものだけ中身を比べる）
            parent = list(range(len(info)))

            def find(a):
                while parent[a] != a:
                    parent[a] = parent[parent[a]]
                    a = parent[a]
                return a

            def union(a, b):
                ra, rb = find(a), find(b)
                if ra != rb:
                    parent[rb] = ra
            by_size = {}
            for idx, t in enumerate(info):
                by_size.setdefault(t[1], []).append(idx)
            exact = set()
            for idxs in by_size.values():
                if len(idxs) < 2:
                    continue
                by_md5 = {}
                for idx in idxs:
                    if self.cancelled:
                        return
                    try:
                        by_md5.setdefault(file_md5(info[idx][0]), []).append(idx)
                    except OSError:
                        pass
                for same in by_md5.values():
                    for idx in same[1:]:
                        union(same[0], idx)
                        exact.add(same[0])
                        exact.add(idx)
            # 見た目が似ているもの
            hs = [(idx, t[4]) for idx, t in enumerate(info) if t[4] is not None]
            th = self.th
            for a in range(len(hs)):
                if self.cancelled:
                    return
                ia, ha = hs[a]
                for b in range(a + 1, len(hs)):
                    if (ha ^ hs[b][1]).bit_count() <= th:
                        union(ia, hs[b][0])
            groups = {}
            for idx in range(len(info)):
                groups.setdefault(find(idx), []).append(idx)
            out = []
            for idxs in groups.values():
                if len(idxs) < 2:
                    continue
                out.append([(info[i][0], info[i][2], info[i][3], info[i][1], i in exact) for i in idxs])
            out.sort(key=lambda g: natural_key(os.path.basename(g[0][0])))
            self.signals.done.emit(self.gen, out)
        except RuntimeError:
            pass


class SimilarWindow(QMainWindow):
    LEVELS = [("そっくりなものだけ", 4), ("ふつう", 8), ("ゆるめ", 12)]
    MAX_FILES = 5000

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.settings = main.settings
        self.setWindowTitle(f"似た写真・重複写真を探す - {APP_NAME}")
        self.resize(1000, 720)
        self.gen = 0
        self.task = None
        self.cache = {}
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.sig = SimilarSignals()
        self.sig.progress.connect(self._on_progress)
        self.sig.done.connect(self._on_done)
        self.groups = []
        self.lists = []

        tb = QToolBar("探す")
        tb.setMovable(False)
        self.addToolBar(tb)
        self.sub_check = QCheckBox("サブフォルダも含める")
        tb.addWidget(self.sub_check)
        tb.addSeparator()
        tb.addWidget(QLabel(" 似ている度合い "))
        self.level = QComboBox()
        self.level.addItems([t for t, _ in self.LEVELS])
        self.level.setCurrentIndex(int(self.settings.value("similar_level", 1)))
        tb.addWidget(self.level)
        b = QPushButton("探す")
        b.clicked.connect(self.start)
        tb.addWidget(b)
        self.level.currentIndexChanged.connect(lambda i: (self.settings.setValue("similar_level", i), self.start()))
        self.sub_check.toggled.connect(lambda *_: self.start())

        central = QWidget()
        lay = QVBoxLayout(central)
        self.progress = QProgressBar()
        self.progress.setTextVisible(True)
        lay.addWidget(self.progress)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        lay.addWidget(self.scroll, 1)
        bottom = QHBoxLayout()
        self.summary = QLabel()
        bottom.addWidget(self.summary, 1)
        self.trash_btn = QPushButton("チェックした写真をゴミ箱へ")
        self.trash_btn.setIcon(theme_icon(["user-trash"], QStyle.SP_TrashIcon))
        self.trash_btn.clicked.connect(self.trash_checked)
        bottom.addWidget(self.trash_btn)
        lay.addLayout(bottom)
        self.setCentralWidget(central)
        a = QAction("閉じる", self)
        a.setShortcut(QKeySequence("Esc"))
        a.triggered.connect(self.close)
        self.addAction(a)

    def start(self):
        folder = self.main.folder
        if not folder:
            return
        self.setWindowTitle(f"似た写真・重複写真を探す：{os.path.basename(folder) or folder} - {APP_NAME}")
        if self.task is not None:
            self.task.cancelled = True
        paths = []
        if self.sub_check.isChecked():
            for root, dirs, files in os.walk(folder):
                dirs[:] = sorted(d for d in dirs if not d.startswith("."))
                for f in sorted(files, key=natural_key):
                    if not f.startswith(".") and is_image(f):
                        paths.append(os.path.join(root, f))
        else:
            paths = [p for p in self.main.all_paths_in_folder() if is_image(p)]
        too_many = len(paths) > self.MAX_FILES
        paths = paths[:self.MAX_FILES]
        self.gen += 1
        self.progress.setRange(0, max(1, len(paths)))
        self.progress.setValue(0)
        self.progress.setFormat("写真を調べています… %v / %m 枚")
        self.progress.show()
        self._show_groups([])
        self.summary.setText(f"多すぎるので最初の {self.MAX_FILES} 枚だけ調べます" if too_many else "")
        th = self.LEVELS[self.level.currentIndex()][1]
        self.task = SimilarTask(self.gen, paths, th, self.sig, self.cache)
        self.task.setAutoDelete(False)
        self.pool.start(self.task)

    def _on_progress(self, gen, done, total):
        if gen == self.gen:
            self.progress.setValue(done)
            if done >= total:
                self.progress.setFormat("見比べています…")

    def _on_done(self, gen, groups):
        if gen != self.gen:
            return
        self.task = None
        self.progress.hide()
        self._show_groups(groups)

    def _show_groups(self, groups):
        self.groups = groups
        self.lists = []
        holder = QWidget()
        v = QVBoxLayout(holder)
        if not groups and self.task is None and self.gen:
            lab = QLabel("似た写真・重複している写真は見つかりませんでした。")
            lab.setStyleSheet("color:gray;font-size:12pt;padding:30px")
            v.addWidget(lab)
        for gi, g in enumerate(groups, 1):
            same = all(t[4] for t in g)
            title = QLabel(f"<b>グループ {gi}</b>　{len(g)} 枚　"
                           + ("<span style='color:#c0392b'>まったく同じファイル</span>" if same
                              else "よく似た写真"))
            trow = QHBoxLayout()
            trow.addWidget(title)
            cmp_btn = QPushButton("2枚並べて見比べる")
            trow.addWidget(cmp_btn)
            trow.addStretch(1)
            v.addLayout(trow)
            lw = QListWidget()
            lw.setViewMode(QListView.IconMode)
            lw.setFlow(QListView.LeftToRight)
            lw.setWrapping(False)
            lw.setMovement(QListView.Static)
            lw.setIconSize(QSize(150, 150))
            lw.setSpacing(6)
            lw.setFixedHeight(235)
            lw.setSelectionMode(QAbstractItemView.NoSelection)
            # 一番よいもの（画素数→ファイルの大きさ→名前）を残す候補にする
            best = max(range(len(g)), key=lambda i: (g[i][1] * g[i][2], g[i][3],
                                                     [-ord(c) for c in os.path.basename(g[i][0])[:20]]))
            for i, (p, w, h, size, _ex) in enumerate(g):
                img = make_thumbnail(p, 150)
                it = QListWidgetItem(QIcon(QPixmap.fromImage(img)) if not img.isNull() else QIcon(),
                                     f"{os.path.basename(p)}\n{w}×{h}・{human_size(size)}"
                                     + ("\n★残す候補" if i == best else ""))
                it.setData(PATH_ROLE, p)
                it.setToolTip(p)
                it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
                it.setCheckState(Qt.Unchecked if i == best else Qt.Checked)
                it.setSizeHint(QSize(190, 220))
                lw.addItem(it)
            lw.itemChanged.connect(lambda *_: self._update_summary())

            def compare(_=False, lw=lw):
                ps = [lw.item(k).data(PATH_ROLE) for k in range(lw.count())]
                keep = [lw.item(k).data(PATH_ROLE) for k in range(lw.count())
                        if lw.item(k).checkState() == Qt.Unchecked]
                a = keep[0] if keep else ps[0]
                b = next(p for p in ps if p != a)
                self.main.open_compare(a, b)
            cmp_btn.clicked.connect(compare)
            lw.itemDoubleClicked.connect(
                lambda it, lw=lw: self.main.open_viewer_paths(
                    [lw.item(k).data(PATH_ROLE) for k in range(lw.count())], lw.row(it)))
            v.addWidget(lw)
            self.lists.append(lw)
        v.addStretch(1)
        self.scroll.setWidget(holder)
        self._update_summary()

    def checked_paths(self):
        out = []
        for lw in self.lists:
            for k in range(lw.count()):
                it = lw.item(k)
                if it.checkState() == Qt.Checked:
                    out.append(it.data(PATH_ROLE))
        return out

    def _update_summary(self):
        if not self.groups:
            self.trash_btn.setEnabled(False)
            return
        n = sum(len(g) for g in self.groups)
        c = self.checked_paths()
        size = sum(os.path.getsize(p) for p in c if os.path.exists(p))
        self.summary.setText(f"{len(self.groups)} グループ・{n} 枚　｜　チェックした写真 {len(c)} 枚"
                             f"（{human_size(size)}）　※ダブルクリックで大きく表示")
        self.trash_btn.setEnabled(bool(c))

    def trash_checked(self):
        c = self.checked_paths()
        if not c:
            return
        for lw in self.lists:      # 全部にチェックが付いたグループがあれば確認する
            if lw.count() and all(lw.item(k).checkState() == Qt.Checked for k in range(lw.count())):
                if QMessageBox.question(self, "確認", "全部にチェックが付いたグループがあります。\n"
                                        "そのグループの写真は1枚も残りませんが、よろしいですか？",
                                        QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                    return
                break
        if QMessageBox.question(self, "ゴミ箱へ移動", f"チェックした {len(c)} 枚をゴミ箱へ移動しますか？",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes) != QMessageBox.Yes:
            return
        failed = []
        for p in c:
            if move_to_trash(p):
                self.main._remove_path(p)
                if FAV:
                    FAV.remove(p)
            else:
                failed.append(os.path.basename(p))
        if failed:
            QMessageBox.warning(self, "一部失敗", "ゴミ箱へ移動できなかったもの：\n" + "\n".join(failed))
        gone = set(c) - {p for p in c if os.path.exists(p)}
        groups = [[t for t in g if t[0] not in gone] for g in self.groups]
        self._show_groups([g for g in groups if len(g) >= 2])
        self.main.statusBar().showMessage(f"{len(gone)} 枚をゴミ箱へ移動しました", 6000)

    def closeEvent(self, e):
        if self.task is not None:
            self.task.cancelled = True
        super().closeEvent(e)


# ----------------------------------------------------------------------
# 一覧の見た目（「2026年10月」の見出しを1行まるごと使って表示）
# ----------------------------------------------------------------------
class ThumbDelegate(QStyledItemDelegate):
    def __init__(self, view, main):
        super().__init__(view)
        self.view, self.main = view, main

    def sizeHint(self, option, index):
        if index.data(HEADER_ROLE):
            w = self.view.viewport().width() - 2 * self.view.spacing() - 2
            return QSize(max(120, w), self.view.fontMetrics().height() + 22)
        s = self.main.thumb_size
        return QSize(s + 20, s + self.view.fontMetrics().height() + 16)

    def paint(self, p, option, index):
        if not index.data(HEADER_ROLE):
            super().paint(p, option, index)
            path = index.data(PATH_ROLE)
            if path and is_video(path):
                p.save()
                p.setRenderHint(QPainter.Antialiasing)
                s = self.main.thumb_size
                c = QPoint(option.rect.center().x(), option.rect.top() + 4 + s // 2)
                r = QRect(0, 0, 40, 40)
                r.moveCenter(c)
                p.setPen(QPen(QColor(255, 255, 255, 220), 2))
                p.setBrush(QColor(0, 0, 0, 130))
                p.drawEllipse(r)
                tri = QPainterPath()
                tri.moveTo(c.x() - 6, c.y() - 10)
                tri.lineTo(c.x() - 6, c.y() + 10)
                tri.lineTo(c.x() + 11, c.y())
                tri.closeSubpath()
                p.fillPath(tri, QColor(255, 255, 255))
                p.restore()
            if FAV is not None and path and FAV.has(path):
                p.save()
                p.setRenderHint(QPainter.Antialiasing)
                r = QRect(option.rect.right() - 30, option.rect.top() + 4, 24, 24)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(0, 0, 0, 120))
                p.drawEllipse(r)
                f = QFont(option.font)
                f.setPixelSize(17)
                p.setFont(f)
                p.setPen(QColor(255, 200, 40))
                p.drawText(r.adjusted(0, -1, 0, 0), Qt.AlignCenter, "★")
                p.restore()
            return
        p.save()
        r = option.rect
        f = QFont(option.font)
        f.setBold(True)
        f.setPointSizeF(f.pointSizeF() * 1.15)
        p.setFont(f)
        p.setPen(option.palette.color(option.palette.ColorRole.Text))
        p.drawText(r.adjusted(8, 0, -8, -6), Qt.AlignLeft | Qt.AlignBottom, index.data(Qt.DisplayRole))
        p.setPen(QPen(QColor(128, 128, 128, 110), 1))
        p.drawLine(r.left() + 6, r.bottom() - 2, r.right() - 6, r.bottom() - 2)
        p.restore()


class DateSignals(QObject):
    done = Signal(int, dict)


class DateScanTask(QRunnable):
    """撮影日時を裏で読み取る"""
    def __init__(self, gen, items, signals):
        super().__init__()
        self.gen, self.items, self.signals = gen, items, signals
        self.cancelled = False

    def run(self):
        res = {}
        for path, mtime in self.items:
            if self.cancelled:
                return
            res[path] = (mtime, read_taken(path))
        if META:
            META.flush()
        try:
            self.signals.done.emit(self.gen, res)
        except RuntimeError:
            pass


SORT_MODES = [("name", "名前"), ("taken", "撮影日時"), ("mtime", "更新日時"), ("size", "サイズ")]


# ----------------------------------------------------------------------
# 撮影場所を地名にする（国土地理院の住所検索を使う）
# ----------------------------------------------------------------------
GSI_REVERSE = "https://mreversegeocoder.gsi.go.jp/reverse-geocoder/LonLatToAddress"
GSI_MUNI = "https://maps.gsi.go.jp/js/muni.js"


class PlaceLookup(QObject):
    found = Signal(float, float, str)     # 緯度, 経度, 地名（無ければ ""）

    def __init__(self, parent=None):
        super().__init__(parent)
        self.nam = QNetworkAccessManager(self)
        base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
        self.muni_file = os.path.join(base, "nagamemado", "muni.js")
        self.muni = None
        self._muni_loading = False
        self._waiting = []          # 市区町村の表を待っている (lat, lon, muniCd, 町名)
        self._asking = set()
        self._load_muni_file()

    def _load_muni_file(self):
        try:
            with open(self.muni_file, encoding="utf-8") as f:
                self._parse_muni(f.read())
        except OSError:
            pass

    def _parse_muni(self, text):
        table = {}
        for key, val in re.findall(r'MUNI_ARRAY\["(\d+)"\]\s*=\s*\'([^\']*)\'', text):
            parts = val.split(",")
            if len(parts) >= 4:
                table[str(int(key))] = parts[1] + parts[3].replace("　", "").replace(" ", "")
        if table:
            self.muni = table

    def _request(self, url):
        req = QNetworkRequest(QUrl(url))
        req.setRawHeader(b"User-Agent", f"Nagamemado/{VERSION}".encode())
        req.setTransferTimeout(15000)
        return self.nam.get(req)

    def lookup(self, lat, lon):
        """地名を返す。覚えていなければ調べ始めて None を返す（分かったら found で知らせる）"""
        cached = META.get_place(lat, lon) if META else None
        if cached is not None:
            return cached
        key = MetaCache.place_key(lat, lon)
        if key not in self._asking:
            self._asking.add(key)
            r = self._request(f"{GSI_REVERSE}?lat={lat:.6f}&lon={lon:.6f}")
            r.finished.connect(lambda r=r, lat=lat, lon=lon, key=key: self._on_reverse(r, lat, lon, key))
        return None

    def _on_reverse(self, reply, lat, lon, key):
        self._asking.discard(key)
        ok = reply.error() == QNetworkReply.NoError
        data = bytes(reply.readAll())
        reply.deleteLater()
        if not ok:
            return                      # つながらないときは覚えずに、次の機会に聞き直す
        try:
            res = json.loads(data.decode("utf-8") or "{}").get("results") or {}
        except ValueError:
            res = {}
        code = res.get("muniCd") or ""
        town = (res.get("lv01Nm") or "").strip()
        if town in ("-", "－", "−"):
            town = ""
        if not code:
            self._done(lat, lon, "")      # 日本の外や海の上
            return
        self._waiting.append((lat, lon, code, town))
        if self.muni is None:
            self._fetch_muni()
        else:
            self._resolve()

    def _fetch_muni(self):
        if self._muni_loading:
            return
        self._muni_loading = True
        r = self._request(GSI_MUNI)
        r.finished.connect(lambda r=r: self._on_muni(r))

    def _on_muni(self, reply):
        self._muni_loading = False
        if reply.error() == QNetworkReply.NoError:
            text = bytes(reply.readAll()).decode("utf-8", "ignore")
            self._parse_muni(text)
            if self.muni:
                try:
                    os.makedirs(os.path.dirname(self.muni_file), exist_ok=True)
                    with open(self.muni_file, "w", encoding="utf-8") as f:
                        f.write(text)
                except OSError:
                    pass
        reply.deleteLater()
        self._resolve()

    def _resolve(self):
        if self.muni is None:
            self._waiting.clear()
            return
        waiting, self._waiting = self._waiting, []
        for lat, lon, code, town in waiting:
            try:
                city = self.muni.get(str(int(code)), "")
            except ValueError:
                city = ""
            self._done(lat, lon, city + town)

    def _done(self, lat, lon, name):
        if META:
            META.put_place(lat, lon, name)
        self.found.emit(lat, lon, name)


# ----------------------------------------------------------------------
# メイン窓（フォルダ＋サムネイル一覧）
# ----------------------------------------------------------------------
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = QSettings(APP_ID, APP_ID)
        self.setWindowTitle(f"{APP_NAME} {VERSION}")
        self.resize(1200, 800)
        self.folder = ""
        self.gen = 0
        self.items = {}          # path -> QStandardItem
        self.requested = set()   # サムネイルを頼んだ path
        self.thumb_size = int(self.settings.value("thumb_size", 160))
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(max(2, min(6, (os.cpu_count() or 4) - 1)))
        self.signals = LoaderSignals()
        self.signals.thumb_done.connect(self._on_thumb)
        self.viewer = None
        self.map_win = None
        self._placeholder = None
        self.entries = []           # 今のフォルダの写真 (名前, サイズ, 更新日時)
        self.taken_cache = {}       # path -> (更新日時, 撮影日時)
        self.date_gen = 0
        self.date_task = None
        self.date_pool = QThreadPool(self)
        self.date_pool.setMaxThreadCount(1)
        self.date_signals = DateSignals()
        self.date_signals.done.connect(self._on_dates)
        self._hint = ""
        self.fav_only = False
        self.map_filter = None      # 地図に見えている写真だけ出すときの一覧
        self.similar_win = None
        self.compare_win = None
        global FAV, META
        if FAV is None:
            FAV = Favorites()
        if META is None:
            META = MetaCache()
        self._meta_timer = QTimer(self, interval=10000, timeout=lambda: META.flush())
        self._meta_timer.start()
        self.places = PlaceLookup(self)
        self.places.found.connect(lambda *_: self._sel_timer.start())
        global THUMB_CACHE_ON
        THUMB_CACHE_ON = self.settings.value("thumb_cache", True, type=bool)
        # マウスを乗せたときの拡大表示
        self.hover_signals = LoaderSignals()
        self.hover_signals.thumb_done.connect(self._on_hover_image)
        self.hover_cache = OrderedDict()
        self.hover_pending = set()
        self._hover_path = None
        self.popup = HoverPopup(self)
        self._hover_timer = QTimer(self, singleShot=True, interval=220, timeout=self._show_hover)

        self._build_ui()
        self._build_actions()
        self.setAcceptDrops(True)

        geo = self.settings.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        st = self.settings.value("splitter")
        if st is not None:
            self.splitter.restoreState(st)

    # --- 画面づくり ---
    def _build_ui(self):
        self.fs_model = QFileSystemModel(self)
        self.fs_model.setFilter(QDir.AllDirs | QDir.NoDotAndDotDot | QDir.Drives)
        self.fs_model.setRootPath("/")
        self.tree = QTreeView()
        self.tree.setModel(self.fs_model)
        for c in (1, 2, 3):
            self.tree.hideColumn(c)
        self.tree.setHeaderHidden(True)
        self.tree.setAnimated(True)
        self.tree.selectionModel().currentChanged.connect(self._on_tree_current)

        self.model = QStandardItemModel(self)
        self.list = QListView()
        self.list.setModel(self.model)
        self.list.setViewMode(QListView.IconMode)
        self.list.setResizeMode(QListView.Adjust)
        self.list.setMovement(QListView.Static)
        self.list.setUniformItemSizes(False)
        self.list.setItemDelegate(ThumbDelegate(self.list, self))
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._context_menu)
        self.list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.list.setTextElideMode(Qt.ElideMiddle)
        self.list.setWordWrap(False)
        self.list.setSpacing(4)
        self.list.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.list.setDragEnabled(False)
        self.list.doubleClicked.connect(lambda idx: self.open_viewer(idx.row()))
        self.list.selectionModel().selectionChanged.connect(lambda *_: self._sel_timer.start())
        self.list.verticalScrollBar().valueChanged.connect(lambda *_: self._vis_timer.start())
        self.list.installEventFilter(self)
        self.list.setMouseTracking(True)
        self.list.viewport().installEventFilter(self)
        self.list.verticalScrollBar().valueChanged.connect(lambda *_: self._hover_cancel())
        self.empty_label = QLabel("このフォルダには写真がありません", self.list.viewport())
        self.empty_label.setStyleSheet("color:gray;font-size:12pt")
        self.empty_label.hide()

        self.splitter = QSplitter()
        self.splitter.addWidget(self.tree)
        self.splitter.addWidget(self.list)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([260, 940])
        self.setCentralWidget(self.splitter)

        self.info = QTextBrowser()
        self.info.setOpenExternalLinks(True)
        self.info.setHtml(info_html(None))
        self.dock = QDockWidget("写真の情報", self)
        self.dock.setObjectName("info_dock")
        self.dock.setWidget(self.info)
        self.dock.setFeatures(QDockWidget.DockWidgetClosable | QDockWidget.DockWidgetMovable)
        self.addDockWidget(Qt.RightDockWidgetArea, self.dock)
        self.resizeDocks([self.dock], [300], Qt.Horizontal)

        self.status = QLabel()
        self.statusBar().addWidget(self.status, 1)

        self._sel_timer = QTimer(self, singleShot=True, interval=120, timeout=self._on_selection)
        self._vis_timer = QTimer(self, singleShot=True, interval=60, timeout=self._request_visible)
        self._size_timer = QTimer(self, singleShot=True, interval=250, timeout=self._apply_thumb_size)

    def _build_actions(self):
        S = QStyle.StandardPixmap
        tb = QToolBar("メイン")
        tb.setObjectName("main_toolbar")
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        tb.setIconSize(QSize(22, 22))
        self.addToolBar(tb)

        def act(text, keys, slot, icon=None, on_list=False, checkable=False):
            a = QAction(text, self)
            if keys:
                a.setShortcuts([QKeySequence(k) for k in keys])
            if icon is not None:
                a.setIcon(icon)
            a.setCheckable(checkable)
            (a.toggled if checkable else a.triggered).connect(slot)
            if on_list:   # 一覧にいるときだけ効くキー（入力欄の Delete などとぶつからないように）
                a.setShortcutContext(Qt.WidgetWithChildrenShortcut)
                self.list.addAction(a)
            else:
                self.addAction(a)
            return a

        self.a_open = act("フォルダを開く", ["Ctrl+O"], self.choose_folder,
                          theme_icon(["folder-open"], S.SP_DirOpenIcon))
        self.a_up = act("上へ", ["Alt+Up"], self.go_up, theme_icon(["go-up"], S.SP_FileDialogToParent))
        self.a_reload = act("再読込", ["Ctrl+R"], lambda: self.load_folder(self.folder, keep_sel=True),
                            theme_icon(["view-refresh"], S.SP_BrowserReload))
        self.a_view = act("大きく表示", [], lambda: self.open_viewer(),
                          theme_icon(["zoom-in", "image-x-generic"], S.SP_FileDialogContentsView))
        self.a_slide = act("スライドショー", ["F5"], lambda: self.open_viewer(slideshow=True),
                           theme_icon(["media-playback-start"], S.SP_MediaPlay))
        self.a_rename = act("名前変更", ["F2"], self.rename_selected,
                            theme_icon(["edit-rename", "document-edit"], S.SP_FileDialogDetailedView), True)
        self.a_copy = act("コピー", ["Ctrl+Shift+C"], lambda: self.copy_move(False),
                          theme_icon(["edit-copy"], S.SP_FileDialogNewFolder), True)
        self.a_move = act("移動", ["Ctrl+Shift+M"], lambda: self.copy_move(True),
                          theme_icon(["go-jump", "folder-move"], S.SP_ArrowForward), True)
        self.a_trash = act("ゴミ箱へ", ["Delete"], self.trash_selected,
                           theme_icon(["user-trash"], S.SP_TrashIcon), True)
        self.a_selall = act("すべて選択", ["Ctrl+A"], self.list.selectAll, None, True)
        self.a_rotr = act("右に90°回転して保存", ["Ctrl+Alt+R"], lambda: self.rotate_selected(True),
                          theme_icon(["object-rotate-right"], S.SP_BrowserReload), True)
        self.a_rotl = act("左に90°回転して保存", ["Ctrl+Alt+L"], lambda: self.rotate_selected(False),
                          theme_icon(["object-rotate-left"], S.SP_BrowserReload), True)
        self.a_files = act("ファイルマネージャで開く", [], self.open_in_file_manager)
        self.a_fav = act("お気に入り（★）を付ける／外す", ["Ctrl+D", "*"], self.toggle_fav_selected,
                         theme_icon(["starred", "emblem-favorite", "bookmark-new"], S.SP_DialogYesButton), True)
        self.a_favonly = act("★の写真だけ表示", ["Ctrl+Shift+D"], self._toggle_fav_only,
                             theme_icon(["starred", "emblem-favorite"], S.SP_DialogYesButton), checkable=True)
        self.a_export = act("位置情報を消して書き出す…", ["Ctrl+E"], self.export_selected,
                            theme_icon(["document-export", "document-send", "mail-send"], S.SP_DialogSaveButton), True)
        self.a_similar = act("似た写真・重複を探す…", ["Ctrl+Shift+F"], self.open_similar,
                             theme_icon(["edit-find", "system-search"], S.SP_FileDialogContentsView))
        self.a_compare = act("2枚並べて見比べる", ["Ctrl+K"], self.compare_selected,
                             theme_icon(["view-dual", "view-split-left-right", "object-columns"],
                                        S.SP_FileDialogDetailedView), True)
        self.a_tilt = act("ミニチュア風に加工（チルトシフト）…", ["Ctrl+T"], self.tilt_selected,
                          theme_icon(["image-x-generic", "applications-graphics"], S.SP_FileDialogContentsView),
                          True)
        self.a_sheet = act("何枚かを1枚にまとめる（L判・A4など）…", ["Ctrl+Shift+P"], self.make_sheet,
                           theme_icon(["document-print", "view-grid"], S.SP_FileDialogListView), True)
        self.a_tsumugi = act("つむぎ窓で動画にする…", [], self.send_to_tsumugi,
                             theme_icon(["tsumugi-mado", "video-x-generic", "applications-multimedia"],
                                        S.SP_MediaPlay), True)
        self.a_map = act("地図で見る", ["Ctrl+G"], self.open_map,
                         theme_icon(["mark-location", "find-location", "applications-geography",
                                     "internet-web-browser"], S.SP_DriveNetIcon))
        self.a_info = self.dock.toggleViewAction()
        self.a_info.setText("情報パネル")
        self.a_info.setShortcut(QKeySequence("Ctrl+I"))
        self.a_info.setIcon(theme_icon(["dialog-information"], S.SP_MessageBoxInformation))

        for a in (self.a_open, self.a_up, self.a_reload, None, self.a_view, self.a_slide, self.a_map,
                  self.a_similar, None,
                  self.a_rename, self.a_copy, self.a_move, self.a_trash, None, self.a_info):
            if a is None:
                tb.addSeparator()
            else:
                tb.addAction(a)

        # パス欄・並び順・サムネイルの大きさ
        bar = QToolBar("場所")
        bar.setObjectName("path_toolbar")
        bar.setMovable(False)
        self.addToolBarBreak()
        self.addToolBar(bar)
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("フォルダの場所（入力して Enter）")
        self.path_edit.returnPressed.connect(lambda: self.load_folder(os.path.expanduser(self.path_edit.text().strip())))
        bar.addWidget(self.path_edit)
        star_btn = QToolButton()
        star_btn.setDefaultAction(self.a_favonly)
        star_btn.setText("★だけ")
        star_btn.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        bar.addWidget(star_btn)
        bar.addWidget(QLabel("　並び順 "))
        self.sort_combo = QComboBox()
        self.sort_combo.addItems([t for _k, t in SORT_MODES])
        mode = self.settings.value("sort_mode", "")
        if not mode:     # 0.3.0 までの設定を引き継ぐ
            mode = {0: "name", 1: "mtime", 2: "size"}.get(int(self.settings.value("sort_key", 0)), "name")
        keys = [k for k, _t in SORT_MODES]
        self.sort_combo.setCurrentIndex(keys.index(mode) if mode in keys else 0)
        self.sort_combo.currentIndexChanged.connect(self._on_sort_changed)
        bar.addWidget(self.sort_combo)
        self.order_btn = QToolButton()
        self.order_btn.setCheckable(True)
        self.order_btn.setChecked(self.settings.value("sort_desc", False, type=bool))
        self.order_btn.toggled.connect(self._on_sort_changed)
        self._update_order_text()
        bar.addWidget(self.order_btn)
        bar.addWidget(QLabel("　大きさ "))
        self.size_slider = QSlider(Qt.Horizontal)
        self.size_slider.setRange(64, 320)
        self.size_slider.setSingleStep(16)
        self.size_slider.setPageStep(32)
        self.size_slider.setValue(self.thumb_size)
        self.size_slider.setFixedWidth(140)
        self.size_slider.valueChanged.connect(lambda *_: self._size_timer.start())
        bar.addWidget(self.size_slider)

        # メニュー
        mb = self.menuBar()
        m = mb.addMenu("ファイル(&F)")
        m.addAction(self.a_open)
        m.addAction(self.a_up)
        m.addAction(self.a_reload)
        m.addAction(self.a_files)
        m.addSeparator()
        m.addAction(act("終了", ["Ctrl+Q"], self.close))
        m = mb.addMenu("編集(&E)")
        for a in (self.a_fav, None, self.a_rotr, self.a_rotl, None, self.a_rename, self.a_copy,
                  self.a_move, self.a_trash, None, self.a_selall):
            m.addSeparator() if a is None else m.addAction(a)
        m = mb.addMenu("表示(&V)")
        m.addAction(self.a_view)
        m.addAction(self.a_slide)
        m.addAction(self.a_favonly)
        m.addAction(self.a_info)
        m.addSeparator()
        m.addAction(act("スライドショーの間隔…", [], self.set_interval))
        self.a_loop = act("スライドショーを繰り返す", [], self._toggle_loop, checkable=True)
        self.a_loop.setChecked(self.settings.value("slide_loop", True, type=bool))
        m.addAction(self.a_loop)
        self.a_hover = act("マウスを乗せるとサムネイルを拡大", [], self._toggle_hover, checkable=True)
        self.a_hover.setChecked(self.settings.value("hover_zoom", True, type=bool))
        m.addAction(self.a_hover)
        self.a_upscale = act("小さい写真も画面いっぱいに拡大", [], self._toggle_upscale, checkable=True)
        self.a_upscale.setChecked(self.settings.value("upscale_small", False, type=bool))
        m.addAction(self.a_upscale)
        self.a_tcache = act("サムネイルを保存して次回から速く表示", [], self._toggle_tcache, checkable=True)
        self.a_tcache.setChecked(THUMB_CACHE_ON)
        m.addAction(self.a_tcache)
        m = mb.addMenu("ツール(&T)")
        m.addAction(self.a_map)
        m.addAction(self.a_similar)
        m.addAction(self.a_compare)
        m.addAction(self.a_tilt)
        m.addAction(self.a_sheet)
        m.addAction(self.a_export)
        m.addSeparator()
        m.addAction(self.a_tsumugi)
        m = mb.addMenu("ヘルプ(&H)")
        m.addAction(act("キー操作の一覧", ["F1"], self.show_keys))
        m.addAction(act(f"{APP_NAME}について", [], self.show_about))

    # --- フォルダ読み込み ---
    def start_location(self):
        last = self.settings.value("last_folder", "")
        if last and os.path.isdir(last):
            return last
        pics = QStandardPaths.writableLocation(QStandardPaths.PicturesLocation)
        if pics and os.path.isdir(pics):
            return pics
        return QDir.homePath()

    def choose_folder(self):
        d = QFileDialog.getExistingDirectory(self, "フォルダを選ぶ", self.folder or QDir.homePath())
        if d:
            self.load_folder(d)

    def go_up(self):
        if self.folder:
            parent = os.path.dirname(self.folder.rstrip("/")) or "/"
            if parent != self.folder:
                self.load_folder(parent)

    def _on_tree_current(self, cur, _prev):
        p = self.fs_model.filePath(cur)
        if p and os.path.normpath(p) != os.path.normpath(self.folder or ""):
            self.load_folder(p, sync_tree=False)

    def sort_mode(self):
        return SORT_MODES[self.sort_combo.currentIndex()][0]

    def _taken_key(self, full, mtime):
        c = self.taken_cache.get(full)
        if c and c[0] == mtime and c[1]:
            return c[1]
        return datetime.datetime.fromtimestamp(mtime).strftime("%Y:%m:%d %H:%M:%S")

    def load_folder(self, path, keep_sel=False, sync_tree=True, select=None):
        if not path or not os.path.isdir(path):
            if path:
                QMessageBox.warning(self, "開けません", f"フォルダが見つかりません：\n{path}")
            return
        path = os.path.abspath(path)
        prev_sel = self.selected_paths() if keep_sel else []
        self.folder = path
        self.settings.setValue("last_folder", path)
        if self.map_win is not None and self.map_win.isVisible():
            self.map_win.load_folder(path)
        self.path_edit.setText(path)
        self.setWindowTitle(f"{os.path.basename(path) or path} - {APP_NAME}")

        if sync_tree:
            idx = self.fs_model.index(path)
            if idx.isValid():
                self.tree.selectionModel().blockSignals(True)
                self.tree.setCurrentIndex(idx)
                self.tree.selectionModel().blockSignals(False)
                self.tree.scrollTo(idx)
                self.tree.expand(idx)

        entries, heic_skipped = [], 0
        try:
            with os.scandir(path) as it:
                for e in it:
                    try:
                        if not e.is_file() or e.name.startswith("."):
                            continue
                        if is_media(e.name):
                            st = e.stat()
                            entries.append((e.name, st.st_size, st.st_mtime))
                        elif os.path.splitext(e.name)[1].lower() in (".heic", ".heif"):
                            heic_skipped += 1
                    except OSError:
                        continue
        except PermissionError:
            QMessageBox.warning(self, "開けません", "このフォルダを読む権限がありません。")
        self.entries = entries
        self._hint = (f"　｜　iPhoneの写真（HEIC）が {heic_skipped} 枚あります。"
                      "表示するには kimageformat6-plugins を入れてください（F1）" if heic_skipped else "")
        if self.list.verticalScrollBar():
            self.list.verticalScrollBar().setValue(0)
        self._populate(select=select, keep=prev_sel)
        if self.sort_mode() == "taken":
            self._scan_dates()

    def _scan_dates(self):
        """撮影日時がまだ分からない写真を裏で読み取る"""
        if self.date_task is not None:
            self.date_task.cancelled = True
        missing = []
        for name, _size, mtime in self.entries:
            full = os.path.join(self.folder, name)
            c = self.taken_cache.get(full)
            if c is None or c[0] != mtime:
                missing.append((full, mtime))
        if not missing:
            return
        self.date_gen += 1
        self.status.setText(f"撮影日時を読み取り中…（{len(missing)} 枚）")
        self.date_task = DateScanTask(self.date_gen, missing, self.date_signals)
        self.date_task.setAutoDelete(False)
        self.date_pool.start(self.date_task)

    def _on_dates(self, gen, res):
        if gen != self.date_gen:
            return
        self.taken_cache.update(res)
        self.date_task = None
        if self.sort_mode() == "taken":
            sb = self.list.verticalScrollBar()
            pos = sb.value()
            self._populate(keep=self.selected_paths(), scroll=False)
            sb.setValue(pos)
            self._vis_timer.start()

    def _populate(self, select=None, keep=None, scroll=True):
        """並べ替えて一覧を作り直す（撮影日時・更新日時のときは月ごとの見出し付き）"""
        mode, desc, folder = self.sort_mode(), self.order_btn.isChecked(), self.folder
        ents = list(self.entries)
        if self.fav_only:
            ents = [e for e in ents if FAV.has(os.path.join(folder, e[0]))]
        if self.map_filter is not None:
            ents = [e for e in ents if os.path.join(folder, e[0]) in self.map_filter]
        if mode == "taken":
            ents.sort(key=lambda e: (self._taken_key(os.path.join(folder, e[0]), e[2]),
                                     natural_key(e[0])), reverse=desc)
        elif mode == "mtime":
            ents.sort(key=lambda e: (e[2], natural_key(e[0])), reverse=desc)
        elif mode == "size":
            ents.sort(key=lambda e: (e[1], natural_key(e[0])), reverse=desc)
        else:
            ents.sort(key=lambda e: natural_key(e[0]), reverse=desc)

        # 作り直してもサムネイルを作り直さなくて済むように取っておく
        old = {p: (it.icon(), it.data(THUMB_ROLE)) for p, it in self.items.items()
               if it.data(THUMB_ROLE) == self.thumb_size}
        self._hover_cancel()
        self.gen += 1
        self.pool.clear()
        self.requested.clear()
        self.items.clear()
        self.model.clear()

        ph = self._placeholder_icon()
        last = None
        self.model.blockSignals(True)
        for name, size, mtime in ents:
            full = os.path.join(folder, name)
            if mode in ("taken", "mtime"):
                k = (self._taken_key(full, mtime) if mode == "taken"
                     else datetime.datetime.fromtimestamp(mtime).strftime("%Y:%m"))
                label = f"{int(k[0:4])}年{int(k[5:7])}月"
                if label != last:
                    h = QStandardItem(label)
                    h.setData(True, HEADER_ROLE)
                    h.setFlags(Qt.ItemIsEnabled)
                    self.model.appendRow(h)
                    last = label
            icon, tsize = old.get(full, (ph, None))
            it = QStandardItem(icon, name)
            it.setData(full, PATH_ROLE)
            it.setData(size, SIZE_ROLE)
            it.setData(mtime, MTIME_ROLE)
            it.setData(tsize, THUMB_ROLE)
            it.setToolTip(name)
            it.setEditable(False)
            self.items[full] = it
            self.model.appendRow(it)
        self.model.blockSignals(False)
        self._apply_grid()
        self.list.reset()

        if not ents:
            if self.entries and self.map_filter is not None:
                self.empty_label.setText("地図に見えている範囲には、このフォルダの写真がありません")
            elif self.entries and self.fav_only:
                self.empty_label.setText("★の付いた写真はありません（Ctrl+D で★を付けられます）")
            else:
                self.empty_label.setText("このフォルダには写真がありません")
        self.empty_label.setVisible(not ents)
        self._place_empty_label()
        if select:
            self._select_path(select)
        elif keep:
            for i, p in enumerate(keep):
                self._select_path(p, add=i > 0)
        self._on_selection()
        self._vis_timer.start()

    def _place_empty_label(self):
        self.empty_label.adjustSize()
        vp = self.list.viewport()
        self.empty_label.move((vp.width() - self.empty_label.width()) // 2, 60)

    def _placeholder_icon(self):
        s = self.thumb_size
        if self._placeholder is None or self._placeholder[0] != s:
            pm = QPixmap(s, s)
            pm.fill(Qt.transparent)
            p = QPainter(pm)
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(128, 128, 128, 50))
            m = s // 10
            p.drawRoundedRect(m, m + s // 8, s - 2 * m, s - 2 * m - s // 4, 6, 6)
            p.end()
            self._placeholder = (s, QIcon(pm))
        return self._placeholder[1]

    def _apply_grid(self):
        s = self.thumb_size
        self.list.setIconSize(QSize(s, s))
        self.list.doItemsLayout()

    def _apply_thumb_size(self):
        s = self.size_slider.value()
        if s == self.thumb_size:
            return
        self.thumb_size = s
        self.settings.setValue("thumb_size", s)
        self.hover_cache.clear()
        self._hover_cancel()
        self.gen += 1
        self.pool.clear()
        self.requested.clear()
        self._apply_grid()
        self._vis_timer.start()

    # --- サムネイルは見えている所から順に作る ---
    def _request_visible(self):
        n = self.model.rowCount()
        if not n:
            return
        vp = self.list.viewport().rect()
        h = vp.height()
        area = vp.adjusted(0, -h // 2, 0, h)   # 少し先まで用意しておく
        for row in range(n):
            idx = self.model.index(row, 0)
            r = self.list.visualRect(idx)
            if r.top() > area.bottom():
                break
            if not r.intersects(area):
                continue
            it = self.model.itemFromIndex(idx)
            path = it.data(PATH_ROLE)
            if path is None or it.data(THUMB_ROLE) == self.thumb_size or path in self.requested:
                continue
            self.requested.add(path)
            self.pool.start(ThumbTask(self.gen, path, self.thumb_size, self.signals))

    def _on_thumb(self, gen, path, img):
        if gen != self.gen:
            return
        it = self.items.get(path)
        if it is None:
            return
        if img.isNull() and is_video(path):
            it.setIcon(theme_icon(["video-x-generic", "applications-multimedia"], QStyle.SP_MediaPlay))
            if not FFMPEG:
                it.setToolTip(f"{it.text()}\n（動画のサムネイルを出すには ffmpeg を入れてください）")
        elif img.isNull():
            it.setIcon(QApplication.style().standardIcon(QStyle.SP_MessageBoxWarning))
            it.setToolTip(f"{it.text()}\n（読み込めませんでした）")
        else:
            it.setIcon(QIcon(QPixmap.fromImage(img)))
        it.setData(self.thumb_size, THUMB_ROLE)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._vis_timer.start()
        self._place_empty_label()

    def eventFilter(self, obj, ev):
        if obj is self.list and ev.type() == ev.Type.KeyPress:
            if ev.key() in (Qt.Key_Return, Qt.Key_Enter):
                self.open_viewer()
                return True
            if ev.key() == Qt.Key_Backspace:
                self.go_up()
                return True
        if obj is self.list and ev.type() == ev.Type.Resize:
            self._vis_timer.start()
        if obj is self.list.viewport():
            t = ev.type()
            if t == QEvent.MouseMove:
                self._hover_move(ev.position().toPoint())
            elif t in (QEvent.Leave, QEvent.MouseButtonPress, QEvent.MouseButtonDblClick,
                       QEvent.Wheel, QEvent.Hide):
                self._hover_cancel()
        return super().eventFilter(obj, ev)

    # --- マウスを乗せたサムネイルの拡大 ---
    def _hover_size(self):
        return max(280, min(520, int(self.thumb_size * 2.2)))

    def _hover_move(self, pos):
        idx = self.list.indexAt(pos)
        path = self.model.itemFromIndex(idx).data(PATH_ROLE) if idx.isValid() else None
        if path == self._hover_path:
            return
        self._hover_path = path
        self.popup.dismiss()
        if path and self.a_hover.isChecked():
            self._hover_timer.start()
        else:
            self._hover_timer.stop()

    def _hover_cancel(self):
        self._hover_timer.stop()
        self._hover_path = None
        self.popup.dismiss()

    def _show_hover(self):
        path = self._hover_path
        it = self.items.get(path)
        if it is None or not self.isActiveWindow() and QApplication.activeWindow() is not None:
            return
        if it.data(THUMB_ROLE) is None:
            return   # まだサムネイルができていない
        s = self.thumb_size
        cell = self.list.visualRect(it.index())
        center_vp = QPoint(cell.center().x(), cell.top() + 4 + s // 2)
        center = self.list.viewport().mapTo(self, center_vp)

        pm = self.hover_cache.get(path)
        if pm is None:
            pm = it.icon().pixmap(QSize(s, s))
            if path not in self.hover_pending:
                self.hover_pending.add(path)
                QThreadPool.globalInstance().start(
                    ThumbTask(0, path, self._hover_size(), self.hover_signals))
        else:
            self.hover_cache.move_to_end(path)
        if pm.isNull():
            return
        w, h = pm.width(), pm.height()
        k = s / max(w, h)
        start = QRect(0, 0, max(1, int(w * k)), max(1, int(h * k)))
        start.moveCenter(center)
        big = self._hover_size()
        k = big / max(w, h)
        target = QRect(0, 0, int(w * k), int(h * k))
        target.moveCenter(center)
        # 窓からはみ出さないように寄せる
        area = self.centralWidget().geometry().adjusted(6, 6, -6, -6)
        if target.left() < area.left():
            target.moveLeft(area.left())
        if target.right() > area.right():
            target.moveRight(area.right())
        if target.top() < area.top():
            target.moveTop(area.top())
        if target.bottom() > area.bottom():
            target.moveBottom(area.bottom())
        self.popup.pop(path, pm, start, target)

    def _on_hover_image(self, _gen, path, img):
        self.hover_pending.discard(path)
        if img.isNull():
            return
        pm = QPixmap.fromImage(img)
        self.hover_cache[path] = pm
        while len(self.hover_cache) > 40:
            self.hover_cache.popitem(last=False)
        self.popup.update_pixmap(path, pm)

    def _toggle_hover(self, on):
        self.settings.setValue("hover_zoom", on)
        if not on:
            self._hover_cancel()

    def changeEvent(self, e):
        if e.type() == QEvent.ActivationChange and not self.isActiveWindow():
            self._hover_cancel()
        super().changeEvent(e)

    # --- 選択と情報 ---
    def selected_rows(self):
        return sorted(i.row() for i in self.list.selectionModel().selectedIndexes()
                      if not i.data(HEADER_ROLE))

    def selected_paths(self):
        return [self.model.item(r).data(PATH_ROLE) for r in self.selected_rows()]

    def all_paths(self):
        out = []
        for r in range(self.model.rowCount()):
            p = self.model.item(r).data(PATH_ROLE)
            if p:
                out.append(p)
        return out

    def _select_path(self, path, add=False):
        if path is None:
            return
        it = self.items.get(path)
        if it is None:
            return
        idx = it.index()
        sm = self.list.selectionModel()
        flag = sm.SelectionFlag.Select if add else sm.SelectionFlag.ClearAndSelect
        sm.setCurrentIndex(idx, flag)
        self.list.scrollTo(idx)

    def _on_selection(self):
        if self.map_win is not None and self.map_win.isVisible():
            sel = self.selected_paths()
            self.map_win.view.set_selected(sel)
            if len(sel) == 1:
                self.map_win.view.center_on(sel[0])
        paths = self.selected_paths()
        total = len(self.items)
        note = []
        if self.fav_only:
            note.append("★だけ表示中")
        if self.map_filter is not None:
            note.append("地図の範囲だけ表示中")
        sfx = f"（{'・'.join(note)}）" if note else ""
        if not paths:
            self.info.setHtml(info_html(None))
            self.status.setText(f"{total} 枚の写真{sfx}{self._hint}")
            return
        if len(paths) == 1:
            p = paths[0]
            place = None
            g = read_gps(p)
            if g:
                place = self.places.lookup(g[0], g[1])
            self.info.setHtml(info_html(p, place))
            it = self.items.get(p)
            size = it.data(SIZE_ROLE) if it else 0
            self.status.setText(f"{total} 枚の写真{sfx}　｜　{os.path.basename(p)}（{human_size(size)}）")
        else:
            size = sum(self.items[p].data(SIZE_ROLE) or 0 for p in paths if p in self.items)
            self.info.setHtml(f"<p><b>{len(paths)} 枚</b>を選んでいます<br>合計 {human_size(size)}</p>")
            self.status.setText(f"{total} 枚の写真{sfx}　｜　{len(paths)} 枚選択（{human_size(size)}）")

    def _on_sort_changed(self, *_):
        self._update_order_text()
        self.settings.setValue("sort_mode", self.sort_mode())
        self.settings.setValue("sort_desc", self.order_btn.isChecked())
        if self.folder:
            self._populate(keep=self.selected_paths())
            if self.sort_mode() == "taken":
                self._scan_dates()

    def _update_order_text(self):
        self.order_btn.setText("▼ 降順" if self.order_btn.isChecked() else "▲ 昇順")

    # --- ビューア ---
    def open_viewer(self, row=None, slideshow=False):
        self._hover_cancel()
        paths = self.all_paths()
        if not paths:
            return
        if row is None:
            sel = self.selected_paths()
            start = sel[0] if sel else paths[0]
        else:
            item = self.model.item(row)
            start = item.data(PATH_ROLE) if item is not None else None
            if not start:
                return      # 見出しをダブルクリックしたとき
        self._ensure_viewer().open_list(paths, paths.index(start), slideshow=slideshow)

    def _ensure_viewer(self):
        if self.viewer is None:
            self.viewer = ViewerWindow(self.settings)
            self.viewer.setWindowIcon(self.windowIcon())
            self.viewer.currentChanged.connect(lambda p: self._select_path(p))
            self.viewer.fileTrashed.connect(self._remove_path)
            self.viewer.fileRotated.connect(self._refresh_thumb)
            self.viewer.favoriteChanged.connect(self._on_fav_changed)
        self.viewer.view.upscale_small = self.a_upscale.isChecked()
        return self.viewer

    def open_viewer_paths(self, paths, index=0):
        """地図などから、写真の一覧を指定して大きく表示する"""
        if paths:
            self._ensure_viewer().open_list(paths, index)

    def open_map(self):
        if not self.folder:
            return
        if self.map_win is None:
            self.map_win = MapWindow(self)
            self.map_win.setWindowIcon(self.windowIcon())
        self.map_win.show()
        self.map_win.raise_()
        self.map_win.activateWindow()
        self.map_win.load_folder(self.folder)

    def _remove_path(self, path):
        if FAV is not None:
            FAV.remove(path)
        if self.map_win is not None:
            self.map_win.view.remove_path(path)
        self.hover_cache.pop(path, None)
        if self.popup.path == path:
            self._hover_cancel()
        it = self.items.pop(path, None)
        if it is not None:
            r = it.row()
            self.model.removeRow(r)
            # 中身が無くなった見出しも消す
            prev = self.model.item(r - 1) if r > 0 else None
            nxt = self.model.item(r) if r < self.model.rowCount() else None
            if prev is not None and prev.data(HEADER_ROLE) and (nxt is None or nxt.data(HEADER_ROLE)):
                self.model.removeRow(r - 1)
        self.entries = [e for e in self.entries if os.path.join(self.folder, e[0]) != path]
        self.requested.discard(path)
        self.empty_label.setVisible(not self.items)
        self._on_selection()
        self._vis_timer.start()

    # --- ファイル操作 ---
    def trash_selected(self):
        paths = self.selected_paths()
        if not paths:
            return
        msg = (f"「{os.path.basename(paths[0])}」をゴミ箱へ移動しますか？" if len(paths) == 1
               else f"{len(paths)} 枚の写真をゴミ箱へ移動しますか？")
        if QMessageBox.question(self, "ゴミ箱へ移動", msg, QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.Yes) != QMessageBox.Yes:
            return
        next_row = self.selected_rows()[0]
        failed = []
        for p in paths:
            if move_to_trash(p):
                self._remove_path(p)
            else:
                failed.append(os.path.basename(p))
        if failed:
            QMessageBox.warning(self, "一部失敗", "ゴミ箱へ移動できなかったもの：\n" + "\n".join(failed))
        n = self.model.rowCount()
        if n:
            rows = list(range(min(next_row, n - 1), n)) + list(range(min(next_row, n - 1) - 1, -1, -1))
            for r in rows:
                if self.model.item(r).data(PATH_ROLE):
                    idx = self.model.index(r, 0)
                    self.list.selectionModel().setCurrentIndex(
                        idx, self.list.selectionModel().SelectionFlag.ClearAndSelect)
                    break

    def rotate_selected(self, cw):
        paths = self.selected_paths()
        if not paths:
            return
        bad = [p for p in paths if not can_rotate_save(p)]
        if bad:
            QMessageBox.information(self, "回転して保存",
                                    "この形式の写真は回転して保存できません：\n" +
                                    "\n".join(os.path.basename(p) for p in bad[:10]))
            paths = [p for p in paths if p not in bad]
        failed, hows = [], set()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            for p in paths:
                ok, how = rotate_and_save(p, cw)
                if ok:
                    hows.add(how)
                    self._refresh_thumb(p)
                else:
                    failed.append(f"{os.path.basename(p)}（{how}）")
                QApplication.processEvents()
        finally:
            QApplication.restoreOverrideCursor()
        if failed:
            QMessageBox.warning(self, "回転して保存", "保存できなかったもの：\n" + "\n".join(failed))
        elif paths:
            self.statusBar().showMessage(
                f"{len(paths)} 枚を{'右' if cw else '左'}に回転して保存しました（{'・'.join(sorted(hows))}）", 6000)

    def _refresh_thumb(self, path):
        """回転などで写真が変わったら、サムネイル・情報を作り直す"""
        self.hover_cache.pop(path, None)
        if self.popup.path == path:
            self._hover_cancel()
        it = self.items.get(path)
        if it is not None:
            it.setData(None, THUMB_ROLE)
            self.requested.discard(path)
            self._vis_timer.start()
        if self.viewer is not None:
            self.viewer._cache.pop(path, None)
        if self.map_win is not None:
            self.map_win.view.thumbs.pop(path, None)
            self.map_win.view.hover_cache.pop(path, None)
            self.map_win.view.update()
        if path in self.selected_paths():
            self._sel_timer.start()

    # --- お気に入り ---
    def toggle_fav_selected(self):
        paths = self.selected_paths()
        if not paths:
            return
        on = not all(FAV.has(p) for p in paths)
        FAV.set(paths, on)
        self.statusBar().showMessage(
            f"{len(paths)} 枚に★を付けました" if on else f"{len(paths)} 枚の★を外しました", 4000)
        if self.fav_only and not on:
            self._populate()
        else:
            self.list.viewport().update()
        if self.viewer is not None and self.viewer.isVisible():
            self.viewer._update_status()
            cur = self.viewer.paths[self.viewer.index] if self.viewer.paths else None
            self.viewer.a_fav.setChecked(bool(cur) and FAV.has(cur))

    def _toggle_fav_only(self, on):
        self.fav_only = on
        if self.folder:
            self._populate(keep=self.selected_paths())

    def _on_fav_changed(self, path):
        if self.fav_only:
            self._populate(keep=self.selected_paths())
        else:
            self.list.viewport().update()

    # --- 地図と連動 ---
    def set_map_filter(self, paths):
        if paths is None and self.map_filter is None:
            return
        if paths is not None and self.map_filter is not None and set(paths) == self.map_filter:
            return
        self.map_filter = None if paths is None else set(paths)
        if self.folder:
            keep = self.selected_paths()
            self._populate(keep=keep)

    def all_paths_in_folder(self):
        """絞り込みに関係なく、今のフォルダの写真すべて"""
        return [os.path.join(self.folder, e[0])
                for e in sorted(self.entries, key=lambda e: natural_key(e[0]))]

    # --- 書き出し・似た写真 ---
    def export_selected(self):
        paths = self.selected_paths()
        if not paths:
            QMessageBox.information(self, "位置情報を消して書き出す", "書き出す写真を選んでください。")
            return
        dlg = ExportDialog(self, len(paths), self.settings)
        if dlg.exec() != QDialog.Accepted:
            return
        mode, size, dest = dlg.values()
        if not dest:
            return
        try:
            os.makedirs(dest, exist_ok=True)
        except OSError as e:
            QMessageBox.warning(self, "書き出し", f"書き出し先を作れませんでした：\n{e}")
            return
        done, failed, last = 0, [], None
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            for p in paths:
                target = unique_path(dest, os.path.basename(p))
                ok, written, how = export_clean(p, target, mode, size)
                if ok:
                    done += 1
                    last = written
                else:
                    failed.append(f"{os.path.basename(p)}（{how}）")
                QApplication.processEvents()
        finally:
            QApplication.restoreOverrideCursor()
        what = "撮影場所（位置情報）" if mode == "gps" else "撮影情報すべて"
        msg = f"{done} 枚を、{what}を消して書き出しました。\n書き出し先：{dest}"
        if failed:
            msg += "\n\nできなかったもの：\n" + "\n".join(failed)
        box = QMessageBox(QMessageBox.Warning if failed else QMessageBox.Information, "書き出し", msg, parent=self)
        open_btn = box.addButton("書き出し先を開く", QMessageBox.ActionRole) if done else None
        box.addButton(QMessageBox.Ok)
        box.exec()
        if open_btn is not None and box.clickedButton() is open_btn:
            QDesktopServices.openUrl(QUrl.fromLocalFile(dest))

    # --- 見比べる ---
    def compare_selected(self):
        sel = [p for p in self.selected_paths() if is_image(p)]
        if len(sel) == 1:      # 1枚だけなら、次の写真と比べる
            allp = [p for p in self.all_paths() if is_image(p)]
            i = allp.index(sel[0])
            if i + 1 < len(allp):
                sel.append(allp[i + 1])
            elif i > 0:
                sel.insert(0, allp[i - 1])
        if len(sel) != 2:
            QMessageBox.information(self, "2枚並べて見比べる",
                                    "見比べる写真を2枚選んでください（Ctrl を押しながらクリック）。")
            return
        self.open_compare(sel[0], sel[1])

    def open_compare(self, a, b):
        if self.compare_win is None:
            self.compare_win = CompareWindow(self)
            self.compare_win.setWindowIcon(self.windowIcon())
        self.compare_win.show()
        self.compare_win.raise_()
        self.compare_win.activateWindow()
        self.compare_win.set_pair(a, b)

    # --- ミニチュア風に加工 ---
    def tilt_selected(self, path=None):
        if not path:
            sel = [p for p in self.selected_paths() if is_media(p)]
            if not sel:
                QMessageBox.information(self, "ミニチュア風に加工", "加工する写真か動画を1つ選んでください。")
                return
            path = sel[0]
        if not HAS_PIL:
            QMessageBox.information(self, "ミニチュア風に加工", "この加工には python3-pil が必要です。")
            return
        if is_video(path) and not FFMPEG:
            QMessageBox.information(self, "ミニチュア風に加工", "動画の加工には ffmpeg が必要です。\n"
                                    "端末で  sudo apt install ffmpeg  と打って入れてください。")
            return
        try:
            dlg = (VideoTiltDialog if is_video(path) else TiltShiftDialog)(self, path)
        except Exception as e:
            QMessageBox.warning(self, "ミニチュア風に加工", str(e))
            return
        dlg.exec()

    def after_tilt_saved(self, target):
        if os.path.dirname(target) == self.folder:
            self.load_folder(self.folder, select=target)

    # --- 何枚かを1枚にまとめる ---
    def make_sheet(self):
        paths = [p for p in self.selected_paths() if is_image(p)]
        if len(paths) < 2:
            QMessageBox.information(self, "1枚にまとめる",
                                    "まとめたい写真を2枚以上選んでください（Ctrl を押しながらクリック）。")
            return
        try:
            dlg = SheetDialog(self, paths)
        except Exception as e:
            QMessageBox.warning(self, "1枚にまとめる", str(e))
            return
        dlg.exec()

    # --- つむぎ窓と連携 ---
    def send_to_tsumugi(self):
        sel = self.selected_paths()
        paths = [p for p in sel if is_image(p)]
        if not paths:
            QMessageBox.information(self, "つむぎ窓で動画にする",
                                    "動画にしたい写真を選んでください。\n全部なら Ctrl+A で全部選べます。")
            return
        exe = find_tsumugi()
        if not exe:
            box = QMessageBox(QMessageBox.Information, "つむぎ窓が見つかりません",
                              "写真からスライドショー動画を作る「つむぎ窓」が入っていないようです。\n"
                              "GitHub から DEB を入れると、ここから写真を渡せるようになります。", parent=self)
            dl = box.addButton("つむぎ窓のページを開く", QMessageBox.ActionRole)
            box.addButton(QMessageBox.Close)
            box.exec()
            if box.clickedButton() is dl:
                QDesktopServices.openUrl(QUrl("https://github.com/kenjiiida-commits/TsumugiMado/releases"))
            return
        try:
            subprocess.Popen([exe] + paths, start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as e:
            QMessageBox.warning(self, "つむぎ窓で動画にする", f"つむぎ窓を起動できませんでした：\n{e}")
            return
        skipped = len(sel) - len(paths)
        msg = f"{len(paths)} 枚の写真をつむぎ窓に渡しました"
        if skipped:
            msg += f"（動画 {skipped} 本は渡していません）"
        self.statusBar().showMessage(msg, 6000)

    def open_similar(self):
        if not self.folder:
            return
        if self.similar_win is None:
            self.similar_win = SimilarWindow(self)
            self.similar_win.setWindowIcon(self.windowIcon())
        self.similar_win.show()
        self.similar_win.raise_()
        self.similar_win.activateWindow()
        self.similar_win.start()

    def _context_menu(self, pos):
        idx = self.list.indexAt(pos)
        if idx.isValid() and not idx.data(HEADER_ROLE):
            if not self.list.selectionModel().isSelected(idx):
                self.list.selectionModel().setCurrentIndex(
                    idx, self.list.selectionModel().SelectionFlag.ClearAndSelect)
        if not self.selected_paths():
            return
        self._hover_cancel()
        m = QMenu(self)
        for a in (self.a_view, self.a_slide, self.a_compare, None, self.a_fav, None, self.a_rotr,
                  self.a_rotl, None, self.a_tilt, self.a_sheet, self.a_export, self.a_tsumugi, None,
                  self.a_rename, self.a_copy,
                  self.a_move, self.a_trash):
            m.addSeparator() if a is None else m.addAction(a)
        m.exec(self.list.viewport().mapToGlobal(pos))

    def _toggle_tcache(self, on):
        global THUMB_CACHE_ON
        THUMB_CACHE_ON = on
        self.settings.setValue("thumb_cache", on)

    def rename_selected(self):
        paths = self.selected_paths()
        if len(paths) != 1:
            if paths:
                QMessageBox.information(self, "名前変更", "名前変更は1枚ずつ行います。1枚だけ選んでください。")
            return
        old = paths[0]
        name = os.path.basename(old)
        new, ok = QInputDialog.getText(self, "名前変更", "新しい名前：", QLineEdit.Normal, name)
        new = new.strip()
        if not ok or not new or new == name:
            return
        if "/" in new or new in (".", ".."):
            QMessageBox.warning(self, "名前変更", "その名前は使えません（「/」は入れられません）。")
            return
        if not os.path.splitext(new)[1]:
            new += os.path.splitext(name)[1]   # 拡張子を忘れたら元のを付ける
        dst = os.path.join(os.path.dirname(old), new)
        if os.path.exists(dst):
            QMessageBox.warning(self, "名前変更", "同じ名前のファイルがすでにあります。")
            return
        try:
            os.rename(old, dst)
            FAV.rename(old, dst)
        except OSError as e:
            QMessageBox.warning(self, "名前変更", f"変更できませんでした：\n{e}")
            return
        self.load_folder(self.folder, select=dst)

    def copy_move(self, move):
        paths = self.selected_paths()
        if not paths:
            return
        title = "移動先のフォルダ" if move else "コピー先のフォルダ"
        start = self.settings.value("last_dest", "") or self.folder
        dest = QFileDialog.getExistingDirectory(self, title, start)
        if not dest:
            return
        if os.path.normpath(dest) == os.path.normpath(self.folder):
            QMessageBox.information(self, title, "今のフォルダと同じ場所です。別のフォルダを選んでください。")
            return
        self.settings.setValue("last_dest", dest)
        done, renamed, failed = 0, 0, []
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            for p in paths:
                name = os.path.basename(p)
                target = unique_path(dest, name)
                if os.path.basename(target) != name:
                    renamed += 1
                try:
                    if move:
                        shutil.move(p, target)
                        fav = FAV.has(p)
                        self._remove_path(p)
                        if fav:
                            FAV.set([target], True)     # ★は移動先でも付いたまま
                    else:
                        shutil.copy2(p, target)
                    done += 1
                except OSError as e:
                    failed.append(f"{name}（{e.strerror or e}）")
                QApplication.processEvents()
        finally:
            QApplication.restoreOverrideCursor()
        word = "移動" if move else "コピー"
        msg = f"{done} 枚を{word}しました。"
        if renamed:
            msg += f"\n（同じ名前があったので {renamed} 枚は「名前 (1)」のように名前をずらしました）"
        if failed:
            msg += "\n\nできなかったもの：\n" + "\n".join(failed)
            QMessageBox.warning(self, word, msg)
        else:
            self.statusBar().showMessage(msg.replace("\n", " "), 6000)

    def open_in_file_manager(self):
        if self.folder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.folder))

    # --- 設定 ---
    def set_interval(self):
        cur = float(self.settings.value("slide_interval", 4))
        v, ok = QInputDialog.getDouble(self, "スライドショーの間隔", "何秒ごとに次の写真へ進みますか？",
                                       cur, 1, 600, 1)
        if ok:
            self.settings.setValue("slide_interval", v)
            if self.viewer and self.viewer.slide_timer.isActive():
                self.viewer.slide_timer.setInterval(int(v * 1000))

    def _toggle_loop(self, on):
        self.settings.setValue("slide_loop", on)

    def _toggle_upscale(self, on):
        self.settings.setValue("upscale_small", on)
        if self.viewer:
            self.viewer.view.upscale_small = on
            if self.viewer.view._fit:
                self.viewer.view.fit()

    # --- ヘルプ ---
    def show_keys(self):
        QMessageBox.information(self, "キー操作の一覧", (
            "【一覧の画面】\n"
            "  Enter / ダブルクリック … 大きく表示\n"
            "  F5 … スライドショー\n"
            "  F2 … 名前変更　　Delete … ゴミ箱へ\n"
            "  Ctrl+Shift+C … コピー　　Ctrl+Shift+M … 移動\n"
            "  Backspace / Alt+↑ … 上のフォルダへ\n"
            "  Ctrl+I … 情報パネル　　Ctrl+R … 再読込\n"
            "  Ctrl+G … 地図で見る（位置情報付きの写真を地図に並べる）\n"
            "  Ctrl+Alt+R / Ctrl+Alt+L … 右 / 左に回転して保存（右クリックメニューにもあります）\n"
            "  Ctrl+D / * … お気に入り（★）を付ける・外す　　Ctrl+Shift+D … ★だけ表示\n"
            "  Ctrl+E … 位置情報を消して書き出す（SNS・メール用のコピーを作る）\n"
            "  Ctrl+Shift+F … 似た写真・重複写真を探す\n"
            "  Ctrl+K … 2枚並べて見比べる（1枚だけ選んだときは次の写真と）\n"
            "  Ctrl+T … ミニチュア風に加工（チルトシフト）。大きく表示の画面では T\n"
            "  Ctrl+Shift+P … 選んだ写真を1枚にまとめる（L判・2L判・はがき・A4）\n"
            "  右クリック → つむぎ窓で動画にする … 選んだ写真をつむぎ窓に渡す\n"
            "  マウスを乗せる … サムネイルが大きくなる（表示メニューで切替）\n\n"
            "【大きく表示の画面】\n"
            "  → / Space / PageDown … 次へ（動画のときの Space は再生・一時停止）\n"
            "  Enter … 動画を別のプレイヤーで開く\n"
            "  ← / Backspace / PageUp … 前へ\n"
            "  Home / End … 最初 / 最後\n"
            "  マウスホイール / + / - … 拡大・縮小\n"
            "  0 … 画面に合わせる　　1 … 等倍（100%）\n"
            "  ドラッグ … 写真を動かす\n"
            "  R / L … 右回転 / 左回転（見た目だけ）\n"
            "  Ctrl+S … 今の向きで保存（JPEGは画質そのまま）\n"
            "  * / Ctrl+D … お気に入り（★）\n"
            "  S … スライドショー開始・停止\n"
            "  F / F11 / ダブルクリック … 全画面\n"
            "  I … 撮影情報を重ねて表示\n"
            "  Delete … ゴミ箱へ\n"
            "  Esc … スライドショー停止 → 全画面解除 → 閉じる\n\n"
            "【iPhoneの写真（HEIC）を表示するには】\n"
            "  端末で次を実行してから、ながめ窓を起動し直してください：\n"
            "  sudo apt install kimageformat6-plugins libheif-plugin-libde265"))

    def show_about(self):
        QMessageBox.about(self, f"{APP_NAME}について", (
            f"<h3>{APP_NAME}（Nagamemado） {VERSION}</h3>"
            "<p>Ubuntu用の写真閲覧ソフトです。</p>"
            "<p>作者：飯田顕治<br>ライセンス：MIT</p>"
            f"<p>読める形式：{', '.join(sorted(e[1:] for e in IMAGE_EXTS))}</p>"))

    # --- ドラッグ＆ドロップ ---
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        urls = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if urls:
            self.open_path(urls[0])

    def open_path(self, p):
        p = os.path.abspath(os.path.expanduser(p))
        if os.path.isdir(p):
            self.load_folder(p)
        elif os.path.isfile(p):
            self.load_folder(os.path.dirname(p), select=p)
            if p in self.items:
                self.open_viewer(self.items[p].row())
        else:
            self.load_folder(self.start_location())

    def closeEvent(self, e):
        if META:
            META.flush()
        self.settings.setValue("geometry", self.saveGeometry())
        self.settings.setValue("splitter", self.splitter.saveState())
        self.pool.clear()
        if self.viewer:
            self.viewer.close()
        if self.map_win:
            self.map_win.close()
        if self.similar_win:
            self.similar_win.close()
        if self.compare_win:
            self.compare_win.close()
        super().closeEvent(e)


def find_icon():
    here = os.path.dirname(os.path.abspath(__file__))
    for p in (os.path.join(here, "nagamemado.svg"),
              "/usr/share/icons/hicolor/scalable/apps/nagamemado.svg"):
        if os.path.exists(p):
            return QIcon(p)
    return QIcon.fromTheme("image-viewer")


def main():
    global IMAGE_EXTS
    app = QApplication(sys.argv)
    app.setApplicationName(APP_ID)
    app.setApplicationDisplayName(APP_NAME)
    app.setDesktopFileName(APP_ID)
    IMAGE_EXTS = supported_exts()
    win = MainWindow()
    win.setWindowIcon(find_icon())
    app.setWindowIcon(win.windowIcon())
    win.show()
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    if args:
        win.open_path(args[0])
    else:
        win.load_folder(win.start_location())
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
