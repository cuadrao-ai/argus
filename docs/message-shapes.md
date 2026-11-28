# Saved message shapes

This file records shapes that already exist in the repo. It does not add fields.

`scripts/publish_message_shapes.py` reads the producers named below and writes every marked block. Backend CI and docs CI run that script and fail when the committed blocks are not the rewrite.

`Message` in `src/argus/api/schemas.py` owns the saved-message wire object. The OpenAPI component `Message` in `docs/api/openapi.yaml` is the FastAPI schema of that model, published on `PaginatedMessages`. `ApiMessage` in `web/lib/argus-api.ts` repeats the same fields for fetches.

`Message` in `web/components/chat/types.ts` is the UI row. Hydration builds it from a saved message.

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

`created_at` is a date-time. `metadata` is an object or null. The model types it as `dict[str, Any] | None`, and the OpenAPI property allows any additional properties. The model does not name keys inside `metadata`.

Persisted writers under `src/argus/api` set `role` to `user` or `assistant`. The model still accepts `system` and `tool`.

## UI messages

`Message` in `web/components/chat/types.ts` requires `id` and `role`. `role` is `user` or `ai`. `content` is optional. The type has no `conversation_id` and no `created_at`. Its other fields are optional projections. The type file is the list of those fields.

`hydrateTextMessageFromApi` keeps `role` `user` as `user`. Every other wire role becomes `ai`.

## Untyped gaps

- `Message.metadata` has no key schema.
