"""Bounded JPEG conversion and atomic files under an owner-only directory."""
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import os
import re
import stat
from time import time

from django.conf import settings

MAX_INPUT = 2 * 1024 * 1024
MAX_PIXELS = 4_000_000
MAX_EDGE = 640
MAX_OUTPUT = 128 * 1024
FILE_KEY = re.compile(r"[0-9a-f]{32}\Z")
FILE_NAME = re.compile(r"([0-9a-f]{32})\.(?:jpg|part)\Z")


class MediaError(Exception):
    """Only fixed operational reason codes reach the database."""


class BoundedBuffer(BytesIO):
    def write(self, block):
        if self.tell() + len(block) > MAX_INPUT:
            raise MediaError("input_size")
        return super().write(block)


@dataclass(frozen=True, slots=True)
class OptimizedPhoto:
    content: bytes
    width: int
    height: int

    @property
    def digest(self):
        return sha256(self.content).hexdigest()


def optimize_photo(content):
    # Loading a JPEG in web only needs the standard library.
    from PIL import Image, ImageOps

    if not 0 < len(content) <= MAX_INPUT:
        raise MediaError("input_size")
    try:
        with Image.open(BytesIO(content), formats=["JPEG", "PNG"]) as probe:
            if probe.width * probe.height > MAX_PIXELS:
                raise MediaError("pixels")
            if getattr(probe, "is_animated", False):
                raise MediaError("animated")
            probe.verify()
        with Image.open(BytesIO(content), formats=["JPEG", "PNG"]) as original:
            image = ImageOps.exif_transpose(original)
            image.thumbnail((MAX_EDGE, MAX_EDGE), Image.Resampling.LANCZOS)
            if "A" in image.getbands() or "transparency" in image.info:
                rgba = image.convert("RGBA")
                image = Image.new("RGB", rgba.size, "white")
                image.paste(rgba, mask=rgba.getchannel("A"))
            else:
                image = image.convert("RGB")
            image.info.clear()
            for quality in (82, 68, 54, 40):
                output = BytesIO()
                image.save(output, format="JPEG", quality=quality, optimize=True)
                if output.tell() <= MAX_OUTPUT:
                    return OptimizedPhoto(output.getvalue(), *image.size)
    except Image.DecompressionBombError:
        raise MediaError("pixels") from None
    except (OSError, SyntaxError, ValueError):
        raise MediaError("invalid_image") from None
    raise MediaError("output_size")


@contextmanager
def _directory():
    fd = os.open(settings.PRIVATE_MEDIA_DIR, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise MediaError("private_directory")
        yield fd
    finally:
        os.close(fd)


def _name(key, extension="jpg"):
    if not FILE_KEY.fullmatch(key):
        raise MediaError("invalid_key")
    return f"{key}.{extension}"


def storage_available():
    try:
        with _directory():
            return True
    except (OSError, MediaError):
        return False


def write_photo(key, photo):
    name = _name(key)
    staging = _name(key, "part")
    with _directory() as directory:
        with os.scandir(directory) as entries:
            usage = sum(
                entry.stat(follow_symlinks=False).st_size
                for entry in entries if FILE_NAME.fullmatch(entry.name) and entry.is_file(follow_symlinks=False)
            )
        if usage + len(photo.content) > settings.PRIVATE_MEDIA_QUOTA:
            raise MediaError("quota")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        try:
            os.unlink(staging, dir_fd=directory)
        except FileNotFoundError:
            pass
        fd = os.open(staging, flags, 0o600, dir_fd=directory)
        try:
            with os.fdopen(fd, "wb") as target:
                target.write(photo.content)
                target.flush()
                os.fsync(target.fileno())
            os.replace(staging, name, src_dir_fd=directory, dst_dir_fd=directory)
            os.fsync(directory)
        finally:
            try:
                os.unlink(staging, dir_fd=directory)
            except FileNotFoundError:
                pass


def read_photo(key, *, byte_size=None, digest=""):
    with _directory() as directory:
        fd = os.open(_name(key), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_OUTPUT or info.st_mode & 0o077:
                raise MediaError("invalid_file")
            if byte_size is not None and info.st_size != byte_size:
                raise MediaError("invalid_file")
            content = file.read(MAX_OUTPUT + 1)
    if len(content) != info.st_size or not content.startswith(b"\xff\xd8"):
        raise MediaError("invalid_file")
    if digest and sha256(content).hexdigest() != digest:
        raise MediaError("invalid_file")
    return content


def recover_photo(key):
    from PIL import Image

    content = read_photo(key)
    try:
        with Image.open(BytesIO(content), formats=["JPEG"]) as image:
            if max(image.size) > MAX_EDGE:
                raise MediaError("invalid_file")
            image.load()
            return OptimizedPhoto(content, *image.size)
    except OSError:
        raise MediaError("invalid_file") from None


def delete_photo(key):
    try:
        with _directory() as directory:
            os.unlink(_name(key), dir_fd=directory)
    except FileNotFoundError:
        pass


def sweep_files(referenced, *, grace=600):
    """Single worker writer. Age protects recent files across partial failures."""
    cutoff = time() - grace
    with _directory() as directory, os.scandir(directory) as entries:
        for entry in entries:
            match = FILE_NAME.fullmatch(entry.name)
            if match is None or (entry.name.endswith(".jpg") and match[1] in referenced):
                continue
            try:
                if entry.stat(follow_symlinks=False).st_mtime < cutoff:
                    os.unlink(entry.name, dir_fd=directory)
            except FileNotFoundError:
                pass
