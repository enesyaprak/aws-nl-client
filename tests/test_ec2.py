"""
EC2 tool testleri.

moto'nun @mock_aws decorator'ı fonksiyonu sarıyor; içindeki tüm boto3 çağrıları
gerçek AWS'ye değil, moto'nun bellekteki sahte AWS'sine gidiyor.
"""
import boto3
from moto import mock_aws


@mock_aws
def test_ec2_list_instances_empty():
    # Moto içinde henüz hiç instance yaratmadık - liste boş dönmeli.
    import aws_tools

    result = aws_tools.ec2_list_instances()
    assert result["ok"] is True
    assert result["data"] == []


@mock_aws
def test_ec2_list_instances_with_one():
    # Önce moto içinde bir instance yarat.
    ec2 = boto3.client("ec2", region_name="eu-central-1")
    ec2.run_instances(ImageId="ami-12345678", MinCount=1, MaxCount=1, InstanceType="t3.micro")

    import aws_tools
    result = aws_tools.ec2_list_instances()

    assert result["ok"] is True
    assert len(result["data"]) == 1
    assert result["data"][0]["State"] == "running"
    assert result["data"][0]["Type"] == "t3.micro"


@mock_aws
def test_ec2_stop_and_filter():
    ec2 = boto3.client("ec2", region_name="eu-central-1")
    resp = ec2.run_instances(ImageId="ami-12345678", MinCount=1, MaxCount=1)
    iid = resp["Instances"][0]["InstanceId"]

    import aws_tools
    # stop
    r = aws_tools.ec2_stop_instance(instance_id=iid)
    assert r["ok"] is True
    # Filtre: sadece stopped olanları getir
    stopped = aws_tools.ec2_list_instances(state="stopped")
    assert stopped["ok"] is True
    assert any(i["InstanceId"] == iid for i in stopped["data"])
