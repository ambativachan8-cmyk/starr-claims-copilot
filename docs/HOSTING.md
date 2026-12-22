# Hosting in Mumbai with no stored AWS key

One Google Cloud VM in Mumbai (`asia-south1`) runs the desk. Amazon Bedrock in Mumbai
(`ap-south-1`) reads doubtful pages and clauses. The VM proves who it is instead of holding a key:

1. Google's metadata server gives the VM a signed identity token.
2. AWS STS checks the token and lends the role below for one hour.
3. The desk signs a fixed request with that loan. The result is the bearer token for Bedrock.

`app/aws_key.py` does this in memory and renews ten minutes early. If any step fails the desk
carries on with rules only. It uses the standard library, `httpx` and `defusedxml`, all here
already. AWS's `botocore` gives the same signature but is a 17 MB install with its own error types.

Capitals such as `ACCOUNT_ID` are placeholders. Checked against official docs on 22 December
2026. **Not verified** marks the rest.

## 1. The server

```bash
gcloud config set project PROJECT_ID
gcloud services enable compute.googleapis.com iam.googleapis.com iap.googleapis.com

# An identity with no Google roles. It can prove its name and nothing else.
gcloud iam service-accounts create starr-desk --display-name="Starr claims desk"
gcloud iam service-accounts describe starr-desk@PROJECT_ID.iam.gserviceaccount.com \
  --format="value(uniqueId)"   # SERVICE_ACCOUNT_UNIQUE_ID in the trust policy

# Its own network, because the default one opens SSH to everyone. 1500 matches Docker.
gcloud compute networks create starr --subnet-mode=custom --mtu=1500
gcloud compute networks subnets create starr-mumbai --network=starr \
  --region=asia-south1 --range=10.10.0.0/24
gcloud compute firewall-rules create starr-web --network=starr --allow=tcp:80,tcp:443 \
  --source-ranges=0.0.0.0/0 --target-tags=starr-desk
gcloud compute firewall-rules create starr-ssh-iap --network=starr --allow=tcp:22 \
  --source-ranges=35.235.240.0/20 --target-tags=starr-desk

gcloud compute addresses create starr-ip --region=asia-south1
gcloud compute instances create starr-desk --zone=asia-south1-a \
  --machine-type=e2-standard-2 --image-family=ubuntu-2404-lts-amd64 \
  --image-project=ubuntu-os-cloud --boot-disk-size=30GB --boot-disk-type=pd-balanced \
  --subnet=starr-mumbai --address=starr-ip --tags=starr-desk --shielded-secure-boot \
  --service-account=starr-desk@PROJECT_ID.iam.gserviceaccount.com --scopes=cloud-platform \
  --metadata=enable-oslogin=TRUE

gcloud compute ssh starr-desk --zone=asia-south1-a --tunnel-through-iap
```

Google recommends the `cloud-platform` scope with access controlled by roles. This account has
no roles, so do not add any. Point the domain at the address before running
`scripts/setup_server.sh`. These commands were checked against the reference, **not run**.

**Cost:** about USD 66 a month before tax, traffic and model use: VM 58.75 (0.0805 an hour), address
3.65 (0.005 an hour), 30 GB disk about 3.60. From 22 December to 31 January that is about USD 90.
The address rate is from Google. The VM rate is from gcloud-compute.com and the disk rate is an
estimate, both **not verified** on Google's Mumbai price list. A stopped VM still pays for its disk
and address.

## 2. The AWS role

Trust policy. Google sets `azp` on service account tokens, which changes what the keys mean:

| AWS condition key | Google token field | Value |
| --- | --- | --- |
| `accounts.google.com:aud` | `azp` | the account's unique ID |
| `accounts.google.com:oaud` | `aud` | the audience `app/aws_key.py` asks for |
| `accounts.google.com:sub` | `sub` | the account's unique ID |

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Sid": "OnlyTheDeskServer",
    "Effect": "Allow",
    "Principal": {"Federated": "accounts.google.com"},
    "Action": "sts:AssumeRoleWithWebIdentity",
    "Condition": {"StringEquals": {
      "accounts.google.com:aud": "SERVICE_ACCOUNT_UNIQUE_ID",
      "accounts.google.com:oaud": "starr-claims-desk",
      "accounts.google.com:sub": "SERVICE_ACCOUNT_UNIQUE_ID"
    }}
  }]
}
```

Permission policy: one model, one project, one region, short-lived tokens only.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "AskOneModelInMumbai",
      "Effect": "Allow",
      "Action": "bedrock-mantle:CreateInference",
      "Resource": "arn:aws:bedrock-mantle:ap-south-1:ACCOUNT_ID:project/default",
      "Condition": {"StringLike": {"bedrock-mantle:Model": "*qwen.qwen3-vl-235b-a22b*"}}
    },
    {
      "Sid": "UseAShortLivedToken",
      "Effect": "Allow",
      "Action": "bedrock-mantle:CallWithBearerToken",
      "Resource": "*",
      "Condition": {"StringEquals": {"bedrock-mantle:BearerTokenType": "SHORT_TERM"}}
    }
  ]
}
```

`CallWithBearerToken` accepts no resource. AWS's policy validator found nothing wrong in either
document. **Not verified:** the exact text AWS puts in `bedrock-mantle:Model`, which the docs do
not give. The wildcards accept a bare ID or an ARN. If the first call returns 403, remove that
condition, retry, then narrow it again.

Save the two documents as `trust.json` and `permissions.json`:

```bash
aws iam create-role --role-name starr-reader --assume-role-policy-document file://trust.json
aws iam put-role-policy --role-name starr-reader --policy-name one-model \
  --policy-document file://permissions.json
```

Then in `.env` on the server, with `READER_KEY` empty:

```
READER_URL=https://bedrock-mantle.ap-south-1.api.aws
READER_MODEL=qwen.qwen3-vl-235b-a22b-instruct
READER_ROLE=arn:aws:iam::ACCOUNT_ID:role/starr-reader
READER_INPUT_INR=55
READER_OUTPUT_INR=277
```

The last two are AWS's Mumbai price, $0.62 and $3.13 per million tokens, at about ₹88 to the
dollar. They only feed the cost shown on each claim.

**Where the role is borrowed:** `READER_STS_REGION`, Mumbai by default. That endpoint is on by
default, answers from outside AWS, and keeps the exchange in India. AWS advises regional endpoints:
the global one would send us to Virginia. Loans from any regional endpoint work in every region,
so `ap-southeast-2` is the spare. Only the server's identity goes to STS, never claim data. The
organisation's service control policy limits what the role may do once borrowed.

Check from inside the container. It prints a length, never the token:

```bash
docker compose exec -T desk python -c "from app.aws_key import bearer; print(len(bearer()))"
```

**Not verified** until the VM exists: a container reaching the metadata address, STS accepting the
real Google token, and the service control policy allowing this new role.

## 3. Where claim data goes

- **Processing.** AWS lists this model as In-Region in Mumbai on this endpoint, and says of
  In-Region: "Your requests never leave the AWS Region you specify."
- **Retention.** The API reports mode `default` for this model and lists `none` among its allowed
  modes. AWS says that for such a model Bedrock persists nothing. AWS's list of models whose traffic
  is kept for abuse detection names only OpenAI and Anthropic ones. Content is not shared with
  model providers in any mode.
- **Exception.** An image flagged as apparent child abuse material may be stored, reviewed and
  reported, including to a US body.
- **Enforcing it.** Setting the account to `none` makes this a rule instead of a default. The
  organisation's policy blocks even reading that setting from this account, so its administrator
  must do it. **Not done.**
- **Prompt logs.** Bedrock's invocation logging is off by default and does not capture this
  endpoint at all. Whether other AWS logs hold anything beyond call details was **not verified**.

Sources: AWS [actions and keys](https://docs.aws.amazon.com/service-authorization/latest/reference/list_bedrock-mantle.html),
[Google condition keys](https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_policies_iam-condition-keys.html),
[STS regions](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_temp_region-endpoints.html),
[model regions](https://docs.aws.amazon.com/bedrock/latest/userguide/models-region-compatibility.html),
[retention](https://docs.aws.amazon.com/bedrock/latest/userguide/data-retention.html),
[abuse detection](https://docs.aws.amazon.com/bedrock/latest/userguide/abuse-detection.html),
[logging](https://docs.aws.amazon.com/bedrock/latest/userguide/model-invocation-logging.html).
Google [instance identity](https://docs.cloud.google.com/compute/docs/instances/verifying-instance-identity),
[IAP](https://docs.cloud.google.com/iap/docs/using-tcp-forwarding),
[network prices](https://cloud.google.com/vpc/network-pricing).
