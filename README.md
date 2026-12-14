# Private CDN starter

    pip install -r requirements.txt   # also needs ffmpeg on PATH
    INTERNAL_TOKEN=secret python app.py

Upload + alias in one call (host/path = the URL an old client will request):

    curl -H "X-Internal-Token: secret" -F file=@v1.mp4 \
         -F host=v.cdn.example -F path=videos/abc123.mp4 http://localhost:8080/internal/upload

Transcode, then alias the variant:

    curl -H "X-Internal-Token: secret" -H "Content-Type: application/json" \
         -d '{"sha256":"<sha>","profile":"vine_loop"}' http://localhost:8080/internal/transcode
    curl -H "X-Internal-Token: secret" http://localhost:8080/internal/variant/<sha>/vine_loop

Fetch (supports Range): curl -H "Host: v.cdn.example" -r 0-99 http://localhost:8080/videos/abc123.mp4

Every public request is logged to data/requests.log (host, path, UA, platform, Range).
