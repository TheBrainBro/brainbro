# TinyASR, pinned to a commit, and a small CLI around it (docker/extractor/tinyasr).
# The models ship with the extractor, so transcription needs no runtime downloads.
# The crates.io release reads an older model format, so build from the source.
# Only the code is checked out: the repository also holds every model pack.
FROM rust:1.94-slim-trixie AS tinyasr
WORKDIR /build
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl git \
    && rm -rf /var/lib/apt/lists/*
COPY docker/extractor/tinyasr/Cargo.toml docker/extractor/tinyasr/Cargo.lock ./
COPY docker/extractor/tinyasr/src ./src
RUN git clone --quiet --filter=blob:none --no-checkout https://github.com/dkaraush/tinyasr.git vendor/tinyasr \
    && git -C vendor/tinyasr sparse-checkout set --no-cone /src /include /Cargo.toml /LICENSE \
    && git -C vendor/tinyasr checkout --quiet 82df8aaa266baacd80f54f80459028dd24e55b31 \
    && cargo build --release --locked
# Model packs from a pinned Hugging Face revision, checked by sha256.
RUN mkdir models \
    && for pack in \
        'silero_vad.onnx 4f4fd094f7d05a852d037c5c190c91fd2c0b87047f4f788da63ad7322e7fbc13' \
        'tinylid.bin 40237963d6012b31ac8a62a3efe887f0a1a1a07ed6dd99bf0b3e48b739029876' \
        'en-es-it-pt.tzf 7f2dcfcf16abd076769291aff538afa48ae08697c1ec69b90c7b9896f28b2e20' \
        'fr-de.tzf bad824503ae2250abab9004e36e863746e540209e01200a2294314e185a6b226'; do \
        set -- $pack \
        && curl -fsSL --retry 3 -o "models/$1.gz" "https://huggingface.co/TelegramMessenger/TinyASR/resolve/688bb321efd4609a4ff1378647faba0a6ce4e48e/models/$1.gz" \
        && echo "$2  models/$1.gz" | sha256sum -c - \
        && gunzip "models/$1.gz" \
        || exit 1; \
    done \
    && curl -fsSL --retry 3 -o silero-vad-license https://raw.githubusercontent.com/snakers4/silero-vad/63d4a2a7bfce8cd9bb39ed8fa0afcb5236d73e01/LICENSE

FROM python:3.12-slim-trixie
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg tesseract-ocr tesseract-ocr-eng tesseract-ocr-spa \
    && rm -rf /var/lib/apt/lists/*
COPY --from=tinyasr /build/target/release/tinyasr /usr/local/bin/
COPY --from=tinyasr /build/models /usr/local/share/tinyasr/
COPY --from=tinyasr /build/vendor/tinyasr/LICENSE /build/silero-vad-license /usr/local/share/doc/tinyasr/

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /srv
COPY backend/poetry.lock /tmp/poetry.lock
RUN python -c "import tomllib; packages = tomllib.load(open('/tmp/poetry.lock', 'rb'))['package']; print('\n'.join(p['name'] + '==' + p['version'] for p in packages if p['name'] in ('pillow', 'pillow-heif', 'pypdfium2')))" > /tmp/media.txt \
    && pip install --no-cache-dir -r /tmp/media.txt
COPY backend/apps/items/audio.py backend/apps/items/file_types.py backend/apps/items/extraction_types.py apps/items/
COPY docker/extractor/engine.py docker/extractor/server.py ./
COPY LICENSE /usr/local/share/doc/brainbro-extractor/
USER 65534:65534
EXPOSE 8000
CMD ["python", "server.py"]
