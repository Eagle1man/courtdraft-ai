"""Инструмент лицензирования «Помощника в суде».

Работает на чистом Python (stdlib): генерация RSA-2048, подпись и проверка
PKCS#1 v1.5 / SHA-256. Внешних библиотек и интернета не требует.

Команды:
    python tools/license_tool.py genkeys --out D:\\courtdraft-release\\gpg
    python tools/license_tool.py issue --private <...> --out license.lic \
        --holder "..." --seats 1 --valid-until 2027-11-23
    python tools/license_tool.py verify --license license.lic --public <...>

Приватный ключ хранится ТОЛЬКО у правообладателя и никуда не попадает
в поставку. В программу вшит только публичный ключ.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import secrets
import sys
from pathlib import Path
from typing import Any

FORMAT = 1
PRODUCT = "Помощник в суде"
E = 65537
# Полем RSA-2048: 256 байт.
KEY_BITS = 2048

# DigestInfo для SHA-256 (префикс PKCS#1 v1.5).
SHA256_DIGEST_INFO_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")


# ── Простые числа ─────────────────────────────────────────────────────────


def _is_probable_prime(n: int, rounds: int = 40) -> bool:
    if n < 2:
        return False
    small = [2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37]
    for p in small:
        if n % p == 0:
            return n == p
    d = n - 1
    r = 0
    while d % 2 == 0:
        d //= 2
        r += 1
    for _ in range(rounds):
        a = secrets.randbelow(n - 3) + 2
        x = pow(a, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(r - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _generate_prime(bits: int) -> int:
    while True:
        candidate = secrets.randbits(bits) | (1 << (bits - 1)) | 1
        if _is_probable_prime(candidate):
            return candidate


def generate_keypair() -> tuple[dict[str, int], dict[str, int]]:
    """Вернуть (приватный, публичный) словари с n, e / n, e, d."""
    p = _generate_prime(KEY_BITS // 2)
    q = _generate_prime(KEY_BITS // 2)
    while p == q:
        q = _generate_prime(KEY_BITS // 2)
    n = p * q
    phi = (p - 1) * (q - 1)
    d = pow(E, -1, phi)
    private = {"n": n, "e": E, "d": d}
    public = {"n": n, "e": E}
    return private, public


# ── PKCS#1 v1.5 ───────────────────────────────────────────────────────────


def _em_for_digest(digest: bytes, k: int) -> bytes:
    t = SHA256_DIGEST_INFO_PREFIX + digest
    ps_len = k - 3 - len(t)
    if ps_len < 8:
        raise ValueError("ключ слишком короткий для PKCS#1 v1.5")
    return b"\x00\x01" + b"\xff" * ps_len + b"\x00" + t


def sign_payload(payload: bytes, private: dict[str, int]) -> bytes:
    k = (private["n"].bit_length() + 7) // 8
    digest = hashlib.sha256(payload).digest()
    em = _em_for_digest(digest, k)
    m = int.from_bytes(em, "big")
    s = pow(m, private["d"], private["n"])
    return s.to_bytes(k, "big")


def verify_payload(payload: bytes, signature: bytes, public: dict[str, int]) -> bool:
    k = (public["n"].bit_length() + 7) // 8
    if len(signature) != k:
        return False
    s = int.from_bytes(signature, "big")
    m = pow(s, public["e"], public["n"])
    em = m.to_bytes(k, "big")
    expected = _em_for_digest(hashlib.sha256(payload).digest(), k)
    return secrets.compare_digest(em, expected)


# ── Лицензия ──────────────────────────────────────────────────────────────


def canonical_payload(data: dict[str, Any]) -> bytes:
    """Канонический вид подписываемых полей: без поля signature."""
    clean = {k: v for k, v in data.items() if k != "signature"}
    text = json.dumps(clean, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return text.encode("utf-8")


def make_license(
    *,
    private: dict[str, int],
    holder: str,
    seats: int,
    valid_from: str,
    valid_until: str,
    license_id: str,
    product: str = PRODUCT,
    product_version: str = "1.0.0",
    notes: str = "",
    machine_id: str = "",
    volume_id: str = "",
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "format": FORMAT,
        "license_id": license_id,
        "holder": holder,
        "seats": seats,
        "valid_from": valid_from,
        "valid_until": valid_until,
        "product": product,
        "product_version": product_version,
        "notes": notes,
    }
    if machine_id:
        data["machine_id"] = machine_id.upper()
    if volume_id:
        data["volume_id"] = volume_id.upper()
    sig = sign_payload(canonical_payload(data), private)
    data["signature"] = sig.hex()
    return data


def load_keys(path: Path) -> dict[str, int]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return {k: int(data[k]) for k in ("n", "e", "d") if k in data}


# ── CLI ───────────────────────────────────────────────────────────────────


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("genkeys", help="создать пару ключей")
    g.add_argument("--out", required=True)

    i = sub.add_parser("issue", help="выпустить лицензию")
    i.add_argument("--private", required=True)
    i.add_argument("--out", required=True)
    i.add_argument("--holder", required=True)
    i.add_argument("--seats", type=int, default=1)
    i.add_argument("--valid-from", default="")
    i.add_argument("--valid-until", required=True)
    i.add_argument("--license-id", default="")
    i.add_argument("--product-version", default="1.0.0")
    i.add_argument("--notes", default="")
    i.add_argument("--machine-id", default="",
                   help="HWID компьютера заказчика (из tools/get_hwid.py)")
    i.add_argument("--volume-id", default="",
                   help="ID флешки (из tools/get_usb_id.py) — лицензия только с этой флешки")

    v = sub.add_parser("verify", help="проверить лицензию")
    v.add_argument("--license", required=True)
    v.add_argument("--public", required=True)

    args = parser.parse_args()

    if args.cmd == "genkeys":
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        private, public = generate_keypair()
        (out / "license-private.json").write_text(
            json.dumps({k: str(v) for k, v in private.items()}, indent=2),
            encoding="utf-8",
        )
        (out / "license-public.json").write_text(
            json.dumps({k: str(v) for k, v in public.items()}, indent=2),
            encoding="utf-8",
        )
        print(f"Ключи созданы в {out}")
        print("ВНИМАНИЕ: license-private.json — секрет правообладателя.")
        return 0

    if args.cmd == "issue":
        private = load_keys(Path(args.private))
        lid = args.license_id or secrets.token_hex(8).upper()
        data = make_license(
            private=private,
            holder=args.holder,
            seats=args.seats,
            valid_from=args.valid_from,
            valid_until=args.valid_until,
            license_id=lid,
            product_version=args.product_version,
            notes=args.notes,
            machine_id=args.machine_id,
            volume_id=args.volume_id,
        )
        Path(args.out).write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"Лицензия {lid} выпущена: {args.out}")
        return 0

    # verify
    data = json.loads(Path(args.license).read_text(encoding="utf-8"))
    public = load_keys(Path(args.public))
    sig = bytes.fromhex(data.get("signature", ""))
    ok = verify_payload(canonical_payload(data), sig, public)
    print("ПОДПИСЬ: " + ("OK" if ok else "НЕДЕЙСТВИТЕЛЬНА"))
    print(f"Владелец: {data.get('holder')}")
    print(f"Мест: {data.get('seats')}")
    print(f"Действует до: {data.get('valid_until')}")
    print(f"HWID: {data.get('machine_id') or 'не привязан'}")
    print(f"Флешка: {data.get('volume_id') or 'не привязана'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
