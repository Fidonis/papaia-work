# Measurements

## Search in attached files

`file_search.py` puts the documents of `file_search_questions.json` into one conversation and asks
its questions through `search_files`. Five short documents and one of 300 pages; 14 questions use
words of the passage, 14 say the same in other words. A question counts as found at n when one of
the first n passages comes from its file and holds the expected words.

```sh
cd src/work-bff
uv run --frozen python ../../tests/eval/file_search.py
WORK_EVAL_KEY=... uv run --frozen python ../../tests/eval/file_search.py \
    --url http://localhost:4000 --model papaia-embed
```

The documents are made up, so the second call may send them to any route.

### Results

| Search | Questions | hit@1 | hit@3 | hit@8 |
|---|---|---|---|---|
| by words | words of the passage (14) | 13 | 14 | 14 |
| by words | other words (14) | 3 | 4 | 4 |
| by words and meaning | | not measured yet | | |

The search by meaning has not been measured with a real embedding model; the tests of work-bff
cover it with a made-up one only.
