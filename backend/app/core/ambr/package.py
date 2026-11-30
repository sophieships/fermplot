"""Bounded intake of an uploaded ambr250 station ZIP."""

from __future__ import annotations

import re
import zipfile
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from os import PathLike
from types import TracebackType
from typing import IO, Self

from app.core.ambr.history import HistoryHeader, read_header
from app.core.ambr.refusal import AmbrRefusal, echo
from app.core.digests import Sha256Stream

CATALOG_NAME = "VariableIdentifiers.txt"
EXPERIMENT_NAME = "ambr250 Experiment.txt"
HISTORY_SUFFIX = ".all.csv"
MAX_MEMBERS = 1024
MAX_EXPANDED_BYTES = 128 * 1024 * 1024
_HEAD_BYTES = 64 * 1024
_READ_CHUNK = 1024 * 1024
_SYMLINK_MODE = 0o120000
_FILE_TYPE_MASK = 0o170000
_DRIVE_PREFIX = re.compile(r"^[A-Za-z]:")


@dataclass(frozen=True)
class HistoryMember:
    """A ``*.all.csv`` member and the station and channel its header names."""

    path: str
    header: HistoryHeader


def _invalid_zip(message: str, **context: object) -> AmbrRefusal:
    return AmbrRefusal("ambr_zip_invalid", message, dict(context))


def _check_member(info: zipfile.ZipInfo) -> None:
    name = info.filename
    shown = echo(name)
    parts = (name[:-1] if info.is_dir() else name).split("/")
    if (
        "\\" in name
        or name.startswith("/")
        or _DRIVE_PREFIX.match(name)
        or any(part in ("", ".", "..") for part in parts)
    ):
        raise AmbrRefusal(
            "ambr_zip_member_path_invalid",
            f"ZIP member path {shown!r} is absolute, escapes the archive or uses backslashes",
            {"member": shown},
        )
    if (info.external_attr >> 16) & _FILE_TYPE_MASK == _SYMLINK_MODE:
        raise AmbrRefusal(
            "ambr_zip_member_symlink", f"ZIP member {shown!r} is a symbolic link", {"member": shown}
        )
    if info.flag_bits & 0x1:
        raise AmbrRefusal(
            "ambr_zip_member_encrypted", f"ZIP member {shown!r} is encrypted", {"member": shown}
        )


def _single(files: list[zipfile.ZipInfo], basename: str) -> str:
    paths = [info.filename for info in files if info.filename.rsplit("/", 1)[-1] == basename]
    if not paths:
        raise AmbrRefusal(
            "ambr_required_member_missing",
            f"The station ZIP has no {basename!r}",
            {"basename": basename},
        )
    if len(paths) > 1:
        raise AmbrRefusal(
            "ambr_required_member_duplicate",
            f"The station ZIP has {len(paths)} members named {basename!r}",
            {"basename": basename, "members": [echo(path) for path in sorted(paths)]},
        )
    return paths[0]


class StationPackage:
    """A validated station ZIP whose members are read within the expansion bound.

    Attributes:
        catalog_path: Member path of ``VariableIdentifiers.txt``.
        experiment_path: Member path of ``ambr250 Experiment.txt``.
        histories: Every ``*.all.csv`` member, by path.
        station: The ObjectKey every history member names, or None without histories.
    """

    def __init__(self, zip_path: str | PathLike[str] | IO[bytes]) -> None:
        try:
            self._archive = zipfile.ZipFile(zip_path)
        except (zipfile.BadZipFile, OSError, UnicodeDecodeError) as exc:
            raise _invalid_zip(
                f"The upload is not a readable ZIP archive: {echo(str(exc))}"
            ) from exc
        try:
            self._infos = self._validated_infos()
            files = [info for info in self._infos.values() if not info.is_dir()]
            self.catalog_path = _single(files, CATALOG_NAME)
            self.experiment_path = _single(files, EXPERIMENT_NAME)
            self._full_reads: dict[str, int] = {}
            self.histories = {
                info.filename: HistoryMember(
                    path=info.filename,
                    header=read_header(self._read_head(info), info.filename),
                )
                for info in files
                if info.filename.endswith(HISTORY_SUFFIX)
            }
            self.station = self._common_station()
        except BaseException:
            self._archive.close()
            raise

    def __enter__(self) -> Self:
        """Return the open package."""
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        _traceback: TracebackType | None,
    ) -> None:
        """Close the archive."""
        self._archive.close()

    def _validated_infos(self) -> dict[str, zipfile.ZipInfo]:
        infos = self._archive.infolist()
        if len(infos) > MAX_MEMBERS:
            raise AmbrRefusal(
                "ambr_zip_too_many_members",
                f"The station ZIP has {len(infos)} members; the limit is {MAX_MEMBERS}",
                {"members": len(infos), "limit": MAX_MEMBERS},
            )
        by_name: dict[str, zipfile.ZipInfo] = {}
        for info in infos:
            _check_member(info)
            if info.filename in by_name:
                raise AmbrRefusal(
                    "ambr_zip_member_duplicate",
                    f"The station ZIP holds {echo(info.filename)!r} more than once",
                    {"member": echo(info.filename)},
                )
            by_name[info.filename] = info
        declared = sum(info.file_size for info in infos)
        if declared > MAX_EXPANDED_BYTES:
            raise AmbrRefusal(
                "ambr_zip_too_large",
                f"The station ZIP expands to {declared} bytes; the limit is {MAX_EXPANDED_BYTES}",
                {"expanded_bytes": declared, "limit": MAX_EXPANDED_BYTES},
            )
        return by_name

    def _common_station(self) -> str | None:
        stations: dict[str, list[str]] = {}
        for member in self.histories.values():
            stations.setdefault(member.header.object_key, []).append(member.path)
        if len(stations) > 1:
            raise AmbrRefusal(
                "ambr_station_mismatch",
                f"History members name {len(stations)} different stations",
                {
                    "stations": {
                        echo(key): [echo(path) for path in sorted(paths)]
                        for key, paths in sorted(stations.items())
                    }
                },
            )
        return next(iter(stations), None)

    def _read_head(self, info: zipfile.ZipInfo) -> bytes:
        try:
            with self._archive.open(info) as stream:
                return stream.read(_HEAD_BYTES)
        except (zipfile.BadZipFile, zlib.error, NotImplementedError) as exc:
            raise _invalid_zip(
                f"ZIP member {echo(info.filename)!r} cannot be read: {echo(str(exc))}",
                member=echo(info.filename),
            ) from exc

    def declared_size(self, path: str) -> int:
        """Return the uncompressed size the ZIP declares for a member, the most it reads."""
        return self._infos[path].file_size

    def read(self, path: str) -> bytes:
        """Return a member's bytes, refusing more than the archive allows.

        Raises:
            AmbrRefusal: ``ambr_zip_too_large`` when the bytes read across distinct members
                pass ``MAX_EXPANDED_BYTES``, ``ambr_zip_invalid`` for a corrupt member or
                one whose content differs from its declared size.
        """
        return b"".join(self._chunks(path))

    def sha256(self, path: str) -> str:
        """Return a member's SHA-256 hex digest, hashed chunk by chunk within the same bound.

        Raises:
            AmbrRefusal: ``ambr_zip_too_large`` past ``MAX_EXPANDED_BYTES``,
                ``ambr_zip_invalid`` for a corrupt member.
        """
        digest = Sha256Stream()
        for chunk in self._chunks(path):
            digest.update(chunk)
        return digest.hexdigest()

    def _chunks(self, path: str) -> Iterator[bytes]:
        info = self._infos[path]
        others = sum(size for name, size in self._full_reads.items() if name != path)
        size = 0
        try:
            with self._archive.open(info) as stream:
                while chunk := stream.read(_READ_CHUNK):
                    size += len(chunk)
                    if others + size > MAX_EXPANDED_BYTES:
                        raise AmbrRefusal(
                            "ambr_zip_too_large",
                            f"Reading ZIP member {echo(path)!r} passes the expansion limit of "
                            f"{MAX_EXPANDED_BYTES} bytes",
                            {"member": echo(path), "limit": MAX_EXPANDED_BYTES},
                        )
                    yield chunk
        except (zipfile.BadZipFile, zlib.error, NotImplementedError) as exc:
            raise _invalid_zip(
                f"ZIP member {echo(path)!r} cannot be read: {echo(str(exc))}", member=echo(path)
            ) from exc
        self._full_reads[path] = size
