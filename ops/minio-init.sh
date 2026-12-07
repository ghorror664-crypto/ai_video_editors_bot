#!/bin/sh
set -eu

mc alias set local http://minio:9000 "$MINIO_ROOT_USER" "$MINIO_ROOT_PASSWORD"
until mc ready local; do sleep 2; done
mc mb --ignore-existing "local/$S3_BUCKET"
mc anonymous set none "local/$S3_BUCKET"
cat > /tmp/video-editor-policy.json <<EOF
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
      "Resource": ["arn:aws:s3:::${S3_BUCKET}/*"]
    }
  ]
}
EOF
mc admin policy create local video-editor-app /tmp/video-editor-policy.json
mc admin user add local "$S3_ACCESS_KEY" "$S3_SECRET_KEY" || true
mc admin policy attach local video-editor-app --user "$S3_ACCESS_KEY"
cat > /tmp/cors.xml <<EOF
<CORSConfiguration>
  <CORSRule>
    <AllowedOrigin>${FRONTEND_ORIGIN}</AllowedOrigin>
    <AllowedMethod>POST</AllowedMethod>
    <AllowedMethod>PUT</AllowedMethod>
    <AllowedMethod>GET</AllowedMethod>
    <AllowedMethod>HEAD</AllowedMethod>
    <AllowedHeader>*</AllowedHeader>
    <ExposeHeader>ETag</ExposeHeader>
    <MaxAgeSeconds>1800</MaxAgeSeconds>
  </CORSRule>
</CORSConfiguration>
EOF
mc cors set "local/$S3_BUCKET" /tmp/cors.xml
