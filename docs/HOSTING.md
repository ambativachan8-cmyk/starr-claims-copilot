# Hosting in Mumbai with no stored AWS key

One Google Cloud VM in Mumbai (`asia-south1`) runs the desk. Amazon Bedrock in Mumbai
(`ap-south-1`) reads doubtful pages and clauses. The VM proves who it is instead of holding a key:

1. Google's metadata server gives the VM a signed identity token.
2. AWS STS checks the token and lends the role below for one hour.
3. The desk signs a fixed request with that loan. The result is the bearer token for Bedrock.

`app/aws_key.py` does this in memory and renews ten minutes early. If any step fails the desk
carries on with rules only and asks again 30 seconds later. If Bedrock refuses the token before
its time, the desk borrows a new one and repeats the call once. It uses the standard library,
`httpx` and `defusedxml`, all here already. AWS's `botocore` gives the same signature but is a 17 MB install with its own error types.

**Live since 22 December 2026** at <https://starr.34-93-14-134.sslip.io>, with a
certificate from Let's Encrypt. `/health` answers publicly and every desk page returns 401 without a
login. SSH is reachable only through Google's IAP. Ports 22, 8011, 8080 and 2019 are closed from the
internet.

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
  --machine-type=t2d-standard-4 --image-family=ubuntu-2404-lts-amd64 \
  --image-project=ubuntu-os-cloud --boot-disk-size=30GB --boot-disk-type=pd-balanced \
  --subnet=starr-mumbai --address=starr-ip --tags=starr-desk --shielded-secure-boot \
  --service-account=starr-desk@PROJECT_ID.iam.gserviceaccount.com --scopes=cloud-platform \
  --metadata=enable-oslogin=TRUE

# Daily snapshots for a week. Without a location Google may keep them outside India.
gcloud compute resource-policies create snapshot-schedule starr-daily --region=asia-south1 \
  --daily-schedule --start-time=21:00 --max-retention-days=7 --storage-location=asia-south1
gcloud compute disks add-resource-policies starr-desk --zone=asia-south1-a \
  --resource-policies=starr-daily

gcloud compute ssh starr-desk --zone=asia-south1-a --tunnel-through-iap
```

Google recommends the `cloud-platform` scope with access controlled by roles. This account has
no roles, so do not add any. Point the domain at the address before running
`scripts/setup_server.sh`. A script version of these commands was run on 22 December, and the
server, network, firewall, address and snapshot schedule exist. Two settings were added that are not
shown above: deletion protection, and a Google-side stop on 1 February 2027.

**Cost, an estimate and not yet a bill:** about USD 119 for the 40 days to 31 January, from Google's Mumbai price list, with disk,
address, snapshots and 10 GB of traffic. 18% GST makes it about USD 140, inside the USD 300 trial
credit. That machine has four real cores, which page reading uses. `e2-standard-2` costs about USD 89
and is the fallback. A stopped VM still pays for its disk and address.

**Why the model stays on AWS:** a new Google trial cannot spend its credit on Vertex AI models.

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
document. The docs do not give the exact text AWS puts in `bedrock-mantle:Model`, so the wildcards
accept a bare ID or an ARN. On the server the Qwen model answered and another model was refused with
403, so the condition works as written.

Save the two documents as `trust.json` and `permissions.json`:

```bash
aws iam create-role --role-name starr-reader --assume-role-policy-document file://trust.json
aws iam put-role-policy --role-name starr-reader --policy-name one-model \
  --policy-document file://permissions.json
```

`scripts/setup_server.sh` asks for these and writes `.env` on the server. With a hosted model it
neither downloads nor starts a local one. To change them later, edit `.env` and run it again:

```
READER_URL=https://bedrock-mantle.ap-south-1.api.aws
READER_MODEL=qwen.qwen3-vl-235b-a22b-instruct
READER_ROLE=arn:aws:iam::ACCOUNT_ID:role/starr-reader
READER_INPUT_INR=55
READER_OUTPUT_INR=277
READER_DAILY_INR=150
READER_TOTAL_INR=1100
```

The two prices are AWS's Mumbai price, $0.62 and $3.13 per million tokens, at about ₹88 to the
dollar. They feed the cost shown on each claim and the daily limit.

**Spending limit:** the evaluation address is public, so a stranger could spend our credit, and AWS
closes this kind of account when the credit runs out. After `READER_DAILY_INR` rupees in a day or
`READER_TOTAL_INR` in all, the desk stops calling the model and the rules carry on. Compose sets 150
and 1,100. The count is kept in `model_spend.json` beside the database, so a restart does not reset
it. A call that times out is counted at its full length, because AWS may still bill it.

**Where the role is borrowed:** `READER_STS_REGION`, Mumbai by default. That endpoint is on by
default, answers from outside AWS, and keeps the exchange in India. AWS advises regional endpoints:
the global one would send us to Virginia. Loans from any regional endpoint work in every region,
so `ap-southeast-2` is the spare. Only the server's identity goes to STS, never claim data. The
organisation's service control policy limits what the role may do once borrowed.

Check from inside the container. It prints a length, never the token:

```bash
docker compose exec -T desk python -c "from app.aws_key import bearer; print(len(bearer()))"
```

**Verified on 22 December** on the server, with nothing pretend. A container reached the metadata
address, STS accepted the real Google token and lent the role for one hour, and Bedrock in Mumbai
answered. After the desk discarded its token it got a fresh one at once. No local model was
downloaded or started. GitHub runs the whole Compose stack on every push with a pretend Google, AWS
and model.

**Hourly renewal, checked on 23 December:** a copy of the desk made one model call, waited 68 minutes until the first key had expired, and called again. A new key had replaced the old one and the model answered.

**Not verified** on the server yet: recovery after a reboot.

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
