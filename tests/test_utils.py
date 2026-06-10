from pixiv_mcp_server import utils


def test_sanitize_filename_replaces_forbidden_characters():
    assert utils._sanitize_filename('a/b\\c*d?e:f"g<h>i|j') == "a_b_c_d_e_f_g_h_i_j"


def test_get_next_params_advances_offset_and_preserves_params():
    current = {"offset": 10, "limit": 5, "keyword": "初音ミク"}

    result = utils._get_next_params(current, total_count=20)

    assert result == {
        "offset": 15,
        "limit": 5,
        "keyword": "初音ミク",
        "has_more": True,
    }
    assert current == {"offset": 10, "limit": 5, "keyword": "初音ミク"}


def test_get_next_params_marks_last_page():
    result = utils._get_next_params({"offset": 15, "limit": 5}, total_count=20)

    assert result["offset"] == 20
    assert result["has_more"] is False


def test_extract_card_from_illust_detects_nsfw_and_preview():
    illust = {
        "id": 123,
        "title": "Example",
        "type": "illust",
        "page_count": 1,
        "total_bookmarks": 42,
        "total_view": 100,
        "x_restrict": 1,
        "image_urls": {"medium": "https://i.pximg.net/img-master/example.jpg"},
        "tags": [{"name": "R-18"}, {"name": "tag2"}],
        "user": {"id": 7, "name": "Artist", "account": "artist"},
    }

    card = utils._extract_card_from_illust(illust)

    assert card["id"] == 123
    assert card["author"] == {"id": 7, "name": "Artist", "account": "artist"}
    assert card["bookmarks"] == 42
    assert card["nsfw"] is True
    assert card["preferred_preview"] == "https://i.pximg.net/img-master/example.jpg"
    assert card["tags"] == ["R-18", "tag2"]
