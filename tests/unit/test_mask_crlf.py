"""메모 복원 시 줄바꿈 보존 테스트."""

from pathlib import Path

from docmill.tools.mask import read_document_text, unmask_document


def test_unmask_keeps_crlf_and_leaves_no_temp_file(tmp_path: Path) -> None:
    """CRLF 메모를 복원해도 줄바꿈이 그대로이고 임시 파일이 남지 않는다."""
    memo = tmp_path / "m.md"
    memo.write_bytes("앞\r\n[전화번호1]\r\n뒤\r\n".encode())
    assert unmask_document(memo, {"[전화번호1]": "010-1234-5678"}) == 1
    assert memo.read_bytes() == "앞\r\n010-1234-5678\r\n뒤\r\n".encode()
    assert [p.name for p in tmp_path.iterdir()] == ["m.md"]


def test_non_utf8_memo_is_not_read_or_rewritten(tmp_path: Path) -> None:
    """UTF-8 이 아닌 메모는 깨진 글자로 읽지 않고, 복원 때도 건드리지 않는다."""
    memo = tmp_path / "old.txt"
    raw = "연락처 [전화번호1]".encode("cp949")
    memo.write_bytes(raw)
    assert read_document_text(memo) == ""
    assert unmask_document(memo, {"[전화번호1]": "010-1234-5678"}) == 0
    assert memo.read_bytes() == raw
