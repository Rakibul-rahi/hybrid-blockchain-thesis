import json
import time

import boto3

from config import Config


class FilebaseUploader:

    # CID polling: exponential backoff instead of fixed 1s x 10.
    # Total wait across all retries is ~2+4+8+8+8+8+8+8+8+8 = ~70s,
    # comfortably covering the 7.2s max upload latency your own
    # evaluation observed on large PDFs, with headroom for slower
    # CID computation under load.
    CID_POLL_MAX_ATTEMPTS = 10
    CID_POLL_INITIAL_DELAY_S = 1
    CID_POLL_MAX_DELAY_S = 8
    CID_POLL_BACKOFF_FACTOR = 2

    def __init__(self):
        self.endpoint_url = (
            Config.FILEBASE_ENDPOINT
        )

    def _get_client_session(
        self,
        bucket_type
    ):

        if bucket_type == "asset":

            return boto3.client(
                "s3",
                endpoint_url=self.endpoint_url,
                aws_access_key_id=
                    Config.FILEBASE_ACCESS_KEY_A,
                aws_secret_access_key=
                    Config.FILEBASE_SECRET_KEY_A
            )

        elif bucket_type == "block":

            return boto3.client(
                "s3",
                endpoint_url=self.endpoint_url,
                aws_access_key_id=
                    Config.FILEBASE_ACCESS_KEY_B,
                aws_secret_access_key=
                    Config.FILEBASE_SECRET_KEY_B
            )

        raise ValueError(
            f"Unknown bucket type: {bucket_type}"
        )

    def upload_data(
        self,
        data_payload,
        destination_filename,
        bucket_type="asset"
    ):

        if bucket_type == "asset":

            target_bucket = (
                Config.USER_ASSET_BUCKET
            )

            content_type = (
                "application/octet-stream"
            )

        elif bucket_type == "block":

            target_bucket = (
                Config.LEDGER_BLOCK_BUCKET
            )

            content_type = (
                "application/json"
            )

            if isinstance(
                data_payload,
                dict
            ):
                data_payload = json.dumps(
                    data_payload,
                    indent=4
                )

        else:
            raise ValueError(
                f"Invalid bucket type: "
                f"{bucket_type}"
            )

        s3_client = self._get_client_session(
            bucket_type
        )

        uploaded = False

        try:

            # ------------------------
            # Upload Object
            # ------------------------
            s3_client.put_object(
                Bucket=target_bucket,
                Key=destination_filename,
                Body=data_payload,
                ContentType=content_type
            )
            uploaded = True

            # ------------------------
            # Wait for CID Generation
            # (exponential backoff, capped)
            # ------------------------
            cid = None
            delay = self.CID_POLL_INITIAL_DELAY_S

            for attempt in range(
                self.CID_POLL_MAX_ATTEMPTS
            ):

                response = (
                    s3_client.head_object(
                        Bucket=target_bucket,
                        Key=destination_filename
                    )
                )

                headers = (
                    response
                    .get(
                        "ResponseMetadata",
                        {}
                    )
                    .get(
                        "HTTPHeaders",
                        {}
                    )
                )

                cid = headers.get(
                    "x-amz-meta-cid"
                )

                if cid:
                    break

                print(
                    f"[FILEBASE] CID not ready yet "
                    f"(attempt {attempt + 1}/"
                    f"{self.CID_POLL_MAX_ATTEMPTS}), "
                    f"retrying in {delay}s"
                )

                time.sleep(delay)
                delay = min(
                    delay * self.CID_POLL_BACKOFF_FACTOR,
                    self.CID_POLL_MAX_DELAY_S
                )

            if not cid:
                # Object exists in the bucket but we never got a
                # CID for it — clean it up rather than leaving an
                # orphaned, unreferenced object behind.
                self._cleanup_orphan(
                    s3_client, target_bucket, destination_filename
                )
                raise RuntimeError(
                    "CID generation timeout — "
                    "uploaded object was removed."
                )

            print(
                f"[FILEBASE] Upload Success"
            )

            print(
                f"[FILEBASE] CID: {cid}"
            )

            return cid

        except Exception as e:

            print(
                f"[FILEBASE ERROR] {e}"
            )

            # If we got past put_object but failed afterwards for a
            # reason other than the CID-timeout path above (which
            # already cleaned up), attempt cleanup here too so we
            # never strand a paid-for, unreferenced object.
            if uploaded and "CID generation timeout" not in str(e):
                self._cleanup_orphan(
                    s3_client, target_bucket, destination_filename
                )

            raise RuntimeError(
                f"Filebase Upload Failed: {e}"
            )

    def _cleanup_orphan(self, s3_client, bucket, key):
        try:
            s3_client.delete_object(Bucket=bucket, Key=key)
            print(
                f"[FILEBASE] Cleaned up orphaned object: "
                f"{bucket}/{key}"
            )
        except Exception as cleanup_exc:
            # Don't let cleanup failure mask the original error —
            # just log it so orphaned objects are at least visible.
            print(
                f"[FILEBASE WARNING] Failed to clean up orphan "
                f"{bucket}/{key}: {cleanup_exc}"
            )