# Saved message shapes

This file records shapes that already exist in the repo. It does not add fields.

`scripts/publish_message_shapes.py` reads the producers named below and writes every marked block. Backend CI and docs CI run that script and fail when the committed blocks are not the rewrite.

`Message` in `src/argus/api/schemas.py` describes historical saved rows. The conversation routes were retired in #2701. The Business workspace reads its records from the Business API.

## Saved message fields

<!-- message-fields -->
| Field | Required |
| --- | --- |
| `id` | yes |
| `conversation_id` | yes |
| `role` | yes |
| `content` | yes |
| `created_at` | yes |
| `metadata` | no |
<!-- /message-fields -->

`role` is the `MessageRole` literal.

<!-- message-roles -->
- `user`
- `assistant`
- `system`
- `tool`
<!-- /message-roles -->

`created_at` is a date-time. `metadata` is an object or null. The model types it as `dict[str, Any] | None`. The model does not name keys inside `metadata`.

Persisted writers under `src/argus/api` set `role` to `user` or `assistant`. The model still accepts `system` and `tool`.

## Untyped gaps

- `Message.metadata` has no key schema.
