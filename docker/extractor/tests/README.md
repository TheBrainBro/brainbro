# Extractor fixtures

`check_transcription.py` sends these recordings through the extractor image's own decoder and
speech recognizer; CI runs it after building the image.

| File | Source | License |
| --- | --- | --- |
| `fleurs-es.ogg` | [Google FLEURS](https://huggingface.co/datasets/google/fleurs), `es_419` test split, id 2001 (`1001146817223348054.wav`) | CC BY 4.0 |
| `fleurs-en.ogg` | [Google FLEURS](https://huggingface.co/datasets/google/fleurs), `en_us` test split, id 1904 (`1003119935936341070.wav`) | CC BY 4.0 |

Both were resampled to 16 kHz mono and encoded as Opus at 16 kbps, without other changes.
FLEURS is by Conneau et al., 2022, "FLEURS: Few-shot Learning Evaluation of Universal
Representations of Speech", licensed under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
