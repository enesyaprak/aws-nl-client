"""IAM read-only tool testleri."""
import boto3
from moto import mock_aws


@mock_aws
def test_iam_list_users():
    iam = boto3.client("iam")
    iam.create_user(UserName="alice")
    iam.create_user(UserName="bob")

    import aws_tools
    r = aws_tools.iam_list_users()
    assert r["ok"] is True
    names = [u["UserName"] for u in r["data"]]
    assert "alice" in names and "bob" in names


@mock_aws
def test_iam_list_roles():
    iam = boto3.client("iam")
    iam.create_role(
        RoleName="my-role",
        AssumeRolePolicyDocument='{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Action":"s3:ListBucket","Resource":"*"}]}',
    )
    import aws_tools
    r = aws_tools.iam_list_roles()
    assert r["ok"] is True
    assert any(role["RoleName"] == "my-role" for role in r["data"])


@mock_aws
def test_iam_get_user_policies():
    iam = boto3.client("iam")
    iam.create_user(UserName="carol")
    iam.put_user_policy(
        UserName="carol",
        PolicyName="inline-read",
        PolicyDocument='{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Action":"s3:ListBucket","Resource":"*"}]}',
    )
    import aws_tools
    r = aws_tools.iam_get_user_policies(user_name="carol")
    assert r["ok"] is True
    assert "inline-read" in r["data"]["InlinePolicies"]
