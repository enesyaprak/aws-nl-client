"""S3 tool testleri."""
import boto3
from moto import mock_aws


@mock_aws
def test_list_buckets_empty():
    import aws_tools
    r = aws_tools.s3_list_buckets()
    assert r["ok"] is True
    assert r["data"] == []


@mock_aws
def test_create_list_delete_object():
    # Moto'da bir bucket ve object yarat.
    s3 = boto3.client("s3", region_name="eu-central-1")
    s3.create_bucket(
        Bucket="my-test",
        CreateBucketConfiguration={"LocationConstraint": "eu-central-1"},
    )
    s3.put_object(Bucket="my-test", Key="hello.txt", Body=b"hi")

    import aws_tools

    buckets = aws_tools.s3_list_buckets()
    assert any(b["Name"] == "my-test" for b in buckets["data"])

    objects = aws_tools.s3_list_objects(bucket="my-test")
    assert objects["ok"] is True
    assert len(objects["data"]) == 1
    assert objects["data"][0]["Key"] == "hello.txt"

    # Presign URL üretilebiliyor mu?
    url = aws_tools.s3_presign_url(bucket="my-test", key="hello.txt")
    assert url["ok"] is True
    assert "hello.txt" in url["data"]["url"]

    # Sil
    d = aws_tools.s3_delete_object(bucket="my-test", key="hello.txt")
    assert d["ok"] is True

    after = aws_tools.s3_list_objects(bucket="my-test")
    assert after["data"] == []


@mock_aws
def test_list_objects_nonexistent_bucket_returns_error():
    import aws_tools
    r = aws_tools.s3_list_objects(bucket="does-not-exist")
    assert r["ok"] is False
    assert "error" in r
