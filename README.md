# mahroum-publisher

Publishes approved posts to Mahroum Tours on Facebook and Instagram through Meta's own API. GitHub Actions runs it every 15 minutes, and right after a change in `posts/`.

This repository is public, because Instagram downloads images from a public link. Never put customer details, supplier prices or keys here.

## Add a post

1. Put the JPEG in `media/`: 1080x1350 for a post, 1080x1920 for a story.
2. Add `posts/<date>-<name>.json`:

```json
{
  "approved": false,
  "type": "post",
  "pages": ["nazareth", "tamra"],
  "networks": ["facebook", "instagram"],
  "publish_at": "2027-01-05T18:00:00+02:00",
  "images": ["example.jpg"],
  "caption": "..."
}
```

3. Run `python publish.py --validate`.
4. Set `approved` to `true` only after Ahmed approves the exact image, text, price, pages and time.

Write phone numbers without a hyphen (`0503178567`). Facebook shows `050-3178567` reversed inside Arabic text.

`type` is `post` (1 to 10 images) or `story` (1 image, no caption). Israel is `+02:00` in winter and `+03:00` in summer.

## Results

`state/<post>.json` holds the result for each destination:

| Status | Meaning |
|---|---|
| `published` | Live |
| `failed` | Meta refused it. Nothing was published there |
| `missed` | More than 6 hours late, so not published |
| `started`, `check_by_hand` | No clear answer. Look at the page before doing anything |

Nothing is retried by itself, so a post cannot go out twice. To try again, first check the page, then remove that destination from the state file and update `publish_at`.

## The key

The Actions secret `META_TOKEN` is a system user token from the "محروم تورز" portfolio for the app Mahroum Publisher. Test it under Actions > publish > Run workflow > `check`.

Tests: `python -m unittest`
