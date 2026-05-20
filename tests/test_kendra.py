"""
Kendra tool & RAG modülü testleri.

Moto Kendra desteği şu an sınırlı (ListIndices/DescribeIndex destekli; Retrieve değil).
Bu yüzden:
  - moto ile test edilebilenler: list_indices, describe_index
  - moto'da olmayanlar (kendra_retrieve, RAG): unittest.mock ile mock'lanır.
"""
from unittest.mock import patch

import boto3
from moto import mock_aws


def test_kendra_list_indices_mocked():
    """
    Moto Kendra CreateIndex'i implement etmediği için boto3 client'ı patch'liyoruz.
    Kendi parser'ımızın doğru çalıştığını doğruluyoruz.
    """
    from datetime import datetime, timezone

    class FakeKendra:
        def list_indices(self):
            return {
                "IndexConfigurationSummaryItems": [
                    {
                        "Id": "idx-1",
                        "Name": "docs",
                        "Edition": "DEVELOPER_EDITION",
                        "Status": "ACTIVE",
                        "CreatedAt": datetime(2025, 1, 1, tzinfo=timezone.utc),
                    }
                ]
            }

    with patch("aws_tools._kendra", return_value=FakeKendra()):
        import aws_tools
        r = aws_tools.kendra_list_indices()
        assert r["ok"] is True
        assert len(r["data"]) == 1
        assert r["data"][0]["Id"] == "idx-1"
        assert r["data"][0]["Status"] == "ACTIVE"


def test_kendra_describe_index_mocked():
    """describe_index parser'ı."""
    class FakeKendra:
        def describe_index(self, Id):
            return {
                "Id": Id,
                "Name": "my-index",
                "Edition": "DEVELOPER_EDITION",
                "Status": "ACTIVE",
                "RoleArn": "arn:aws:iam::1:role/x",
                "DocumentMetadataConfigurations": [{"Name": "title"}, {"Name": "date"}],
                "IndexStatistics": {"TextDocumentStatistics": {"IndexedTextDocumentsCount": 5}},
            }

    with patch("aws_tools._kendra", return_value=FakeKendra()):
        import aws_tools
        r = aws_tools.kendra_describe_index(index_id="abc")
        assert r["ok"] is True
        assert r["data"]["Id"] == "abc"
        assert r["data"]["Name"] == "my-index"
        assert r["data"]["DocumentMetadataConfigurations"] == ["title", "date"]


def test_kendra_list_data_sources_mocked():
    """data_sources parser'ı."""
    from datetime import datetime, timezone

    class FakeKendra:
        def list_data_sources(self, IndexId):
            return {
                "SummaryItems": [
                    {
                        "Id": "ds-1",
                        "Name": "my-s3",
                        "Type": "S3",
                        "Status": "ACTIVE",
                        "CreatedAt": datetime(2025, 1, 1, tzinfo=timezone.utc),
                    }
                ]
            }

    with patch("aws_tools._kendra", return_value=FakeKendra()):
        import aws_tools
        r = aws_tools.kendra_list_data_sources(index_id="idx-1")
        assert r["ok"] is True
        assert len(r["data"]) == 1
        assert r["data"][0]["Type"] == "S3"


def test_kendra_retrieve_mocked():
    """
    Moto Retrieve API'sini henüz desteklemiyor. Boto3 client'ını mock'layıp
    sahte yanıt verelim, parser'ımız doğru çalışıyor mu kontrol edelim.
    """
    fake_response = {
        "QueryId": "q-123",
        "ResultItems": [
            {
                "Id": "p-1",
                "DocumentTitle": "Doc One",
                "DocumentURI": "s3://bucket/doc-one.pdf",
                "Content": "Bu örnek bir doküman içeriği parçasıdır.",
                "ScoreAttributes": {"ScoreConfidence": "HIGH"},
            },
            {
                "Id": "p-2",
                "DocumentTitle": "Doc Two",
                "DocumentURI": "s3://bucket/doc-two.pdf",
                "Content": "İkinci doküman içeriği.",
                "ScoreAttributes": {"ScoreConfidence": "MEDIUM"},
            },
        ],
    }

    class FakeKendra:
        def retrieve(self, **_):
            return fake_response

    with patch("aws_tools._kendra", return_value=FakeKendra()):
        import aws_tools
        r = aws_tools.kendra_retrieve(index_id="abc", query_text="oauth")
        assert r["ok"] is True
        passages = r["data"]["Passages"]
        assert len(passages) == 2
        assert passages[0]["DocumentTitle"] == "Doc One"
        assert passages[0]["ScoreConfidence"] == "HIGH"


def test_rag_retrieve_no_index_returns_error():
    """KENDRA_INDEX_ID boşken retrieve() error döner, raise etmez."""
    import os
    os.environ.pop("KENDRA_INDEX_ID", None)
    # rag modülünü yeniden yükle ki yeni env'i okusun
    import importlib
    import rag
    importlib.reload(rag)

    result = rag.retrieve("herhangi bir soru")
    assert result.is_error
    assert result.is_empty


def test_rag_retrieve_calls_kendra():
    """retrieve() Kendra tool'unu çağırıp Passage objelerine map etmeli."""
    import os
    os.environ["KENDRA_INDEX_ID"] = "fake-index-id"
    import importlib
    import rag
    importlib.reload(rag)

    fake_kendra_result = {
        "ok": True,
        "data": {
            "QueryId": "q-1",
            "Passages": [
                {
                    "Id": "x",
                    "DocumentTitle": "T1",
                    "DocumentURI": "s3://b/k",
                    "Content": "içerik",
                    "ScoreConfidence": "VERY_HIGH",
                }
            ],
        },
    }
    with patch("rag.kendra_retrieve", return_value=fake_kendra_result):
        r = rag.retrieve("soru")
        assert not r.is_error
        assert len(r.passages) == 1
        assert r.passages[0].title == "T1"
        assert r.passages[0].confidence == "VERY_HIGH"


def test_rag_build_context_block_includes_passages():
    """Context block etiketli passage'ları içermeli."""
    import rag
    passages = [
        rag.Passage(id="1", title="Doc A", uri="s3://x", content="içerik A", confidence="HIGH"),
        rag.Passage(id="2", title="Doc B", uri="s3://y", content="içerik B", confidence="MEDIUM"),
    ]
    block = rag.build_context_block(passages)
    assert "[1]" in block and "[2]" in block
    assert "Doc A" in block and "Doc B" in block
    assert "atıflar" in block  # talimat satırı


def test_rag_build_context_respects_max_chars():
    """Çok büyük passage seti max_chars'ı aşmamalı."""
    import rag
    big = "x" * 3000
    passages = [rag.Passage(id=str(i), title=f"D{i}", uri="u", content=big, confidence="HIGH") for i in range(5)]
    block = rag.build_context_block(passages, max_chars=4000)
    assert len(block) < 6000  # header + talimat dahil
    assert "context'e sığmadı" in block
