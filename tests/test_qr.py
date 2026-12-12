"""jarvis/qr.py: the QR codes that pair a phone must actually scan."""
import pytest

from jarvis import qr


def _read(text):
    cv2 = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    g = qr.matrix(text)
    n = len(g) + 8
    img = np.full((n, n), 255, np.uint8)
    for y, row in enumerate(g):
        for x, dark in enumerate(row):
            if dark:
                img[y + 4, x + 4] = 0
    img = cv2.resize(img, (n * 8, n * 8), interpolation=cv2.INTER_NEAREST)
    return len(g), cv2.QRCodeDetector().detectAndDecode(img)[0]


@pytest.mark.parametrize("text", [
    "A", "hello",
    "http://192.168.1.23:47300/#d=ab12cd34&k=Zm9vYmFyYmF6cXV4cXV1eHF1dXhxdXV4cXV1eHF1dXg",
    "http://100.101.102.103:47300/#d=ab12cd34&k=Zm9vYmFyYmF6cXV4cXV1eHF1dXhxdXV4cXV1eHF1dXg",
    "y" * 150,                                    # version 8: has the version blocks
    "z" * 200,
])
def test_codes_scan_back(text):
    size, got = _read(text)
    assert got == text and (size - 17) % 4 == 0


def test_a_pairing_link_is_small():
    link = "http://192.168.100.200:47300/#d=ab12cd34&k=" + "x" * 43
    assert len(qr.matrix(link)) <= 41                # version 6 or less: easy for a phone camera


def test_too_long_is_refused():
    with pytest.raises(ValueError):
        qr.matrix("x" * 400)


def test_svg():
    s = qr.svg("hello")
    assert s.startswith("<svg") and 'viewBox="0 0 29 29"' in s and "<script" not in s
