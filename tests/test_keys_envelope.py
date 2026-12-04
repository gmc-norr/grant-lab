import base64
import os

import pytest
from cryptography.exceptions import InvalidTag

from grant_lab.keys.envelope import (
    LocalMasterKey,
    Sealed,
    WrongMasterKey,
    build_master_key,
    open_sealed,
    seal,
)

KEY = "sk-ant-api03-" + "A" * 40 + "wxyz"


def _master() -> LocalMasterKey:
    return LocalMasterKey(os.urandom(32))


def test_round_trip():
    m = _master()
    s = seal(KEY, aad=b"user_api_keys:1", master=m)
    assert open_sealed(s, aad=b"user_api_keys:1", master=m) == KEY


def test_no_stored_part_contains_the_plaintext_and_each_seal_differs():
    m = _master()
    a = seal(KEY, aad=b"x", master=m)
    b = seal(KEY, aad=b"x", master=m)
    for part in (a.ciphertext, a.nonce, a.wrapped_data_key, a.kek_id.encode()):
        assert KEY.encode() not in part
    assert a.ciphertext != b.ciphertext
    assert a.wrapped_data_key != b.wrapped_data_key


def test_a_sealed_key_is_bound_to_its_aad():
    m = _master()
    s = seal(KEY, aad=b"user_api_keys:1", master=m)
    with pytest.raises(InvalidTag):
        open_sealed(s, aad=b"user_api_keys:2", master=m)


def test_another_master_key_is_refused_by_id():
    s = seal(KEY, aad=b"x", master=_master())
    with pytest.raises(WrongMasterKey):
        open_sealed(s, aad=b"x", master=_master())


def test_a_forged_kek_id_still_fails_to_unwrap():
    s = seal(KEY, aad=b"x", master=_master())
    other = _master()
    forged = Sealed(s.ciphertext, s.nonce, s.wrapped_data_key, other.kek_id)
    with pytest.raises(InvalidTag):
        open_sealed(forged, aad=b"x", master=other)


def test_master_key_needs_32_bytes_and_hides_its_secret():
    with pytest.raises(ValueError):
        LocalMasterKey(b"\x00" * 31)
    secret = os.urandom(32)
    m = LocalMasterKey(secret)
    assert secret.hex() not in repr(m)
    assert m.kek_id.startswith("local:")


def test_build_master_key():
    assert build_master_key(None) is None
    assert build_master_key("") is None
    good = base64.urlsafe_b64encode(os.urandom(32)).decode()
    assert isinstance(build_master_key(good), LocalMasterKey)
    bad = base64.urlsafe_b64encode(os.urandom(16)).decode()
    with pytest.raises(ValueError) as e:
        build_master_key(bad)
    assert bad not in str(e.value)
    with pytest.raises(ValueError) as e:
        build_master_key("not base64 !!")
    assert "not base64" not in str(e.value)
