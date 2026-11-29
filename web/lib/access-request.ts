import { unauthenticatedApiFetch, type ApiLanguage } from "./argus-api";

export async function requestAccess(payload: {
  email: string;
  language: ApiLanguage;
}): Promise<{ accepted: true }> {
  return unauthenticatedApiFetch<{ accepted: true }>(
    "/auth/access-requests",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
  );
}
