"""메모 복원 시 줄바꿈 보존 테스트."""

from pathlib import Path

from docmill.tools.mask import unmask_document


def test_unmask_keeps_crlf_and_leaves_no_temp_file(tmp_path: Path) -> None:
    """CRLF 메모를 복원해도 줄바꿈이 그대로이고 임시 파일이 남지 않는다."""
    memo = tmp_path / "m.md"
    memo.write_bytes("앞\r\n[전화번호1]\r\n뒤\r\n".encode())
    assert unmask_document(memo, {"[전화번호1]": "010-1234-5678"}) == 1
    assert memo.read_bytes() == "앞\r\n010-1234-5678\r\n뒤\r\n".encode()
    assert [p.name for p in tmp_path.iterdir()] == ["m.md"]
