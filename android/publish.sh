#!/bin/sh
# Puts an APK built by GitHub Actions on the home server. The app checks app/version.txt on every
# start and offers to install anything newer than itself.
#
#   android/publish.sh            # newest successful build of main
#   android/publish.sh <run-id>   # a given build, e.g. from a branch for testing
set -eu
NAS=${NAS:-pi-nas@192.168.0.199}
APP=/srv/dev-disk-by-uuid-90cee710-436c-4114-89da-3bba871b1961/appdata/ecookbook/app

run=${1:-$(gh run list --workflow android.yml --branch main --status success --limit 1 --json databaseId --jq '.[0].databaseId')}
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
gh run download "$run" -n eCookBook-apk -D "$tmp"
mv "$tmp/app-release.apk" "$tmp/eCookBook.apk"
# versionCode is the run number (android/app/build.gradle.kts).
gh run view "$run" --json number --jq .number > "$tmp/version.txt"

scp -q "$tmp/eCookBook.apk" "$tmp/version.txt" "$NAS:/tmp/"
ssh "$NAS" "sudo mkdir -p $APP/web/app && sudo cp /tmp/eCookBook.apk /tmp/version.txt $APP/web/app/ && sudo chown -R --reference=$APP $APP/web/app && rm /tmp/eCookBook.apk /tmp/version.txt"
echo "Published build $(cat "$tmp/version.txt") (run $run)."
