import type { AddedReceiptPart, GrantedSpace, ReceiptSummary } from "../../lib/business-api";
import type { BusinessDataSource } from "../../components/business-app/business-data";

export type Upload = { key: string; grant: string | null | undefined };
type Answer = "lost" | "ok";

const permissions = ["read", "prepare", "approve", "manage", "download", "export", "assign_owner"];
export const ownSpace = { space_id: "own-space", name: "Negocio propio sintético", grant_id: "grant-own", role: "owner", business_role: "owner", permissions, capabilities: ["read", "prepare", "approve"], access_seen: true } satisfies GrantedSpace;
export const clientSpace = { space_id: "client-admin", name: "Ferretería sintética", grant_id: "grant-admin", role: "accountant", business_role: "admin", permissions: permissions.slice(0, -1), capabilities: ["read", "prepare"], access_seen: true } satisfies GrantedSpace;

/**
 * The Business workspace with its Bandeja header, the way the app mounts it, driven through the Agregar door.
 * `uploadAnswers` script each file upload, in order; with none, the fixture's own upload answers.
 * When `spaces` are given, the person starts in the second one.
 */
export async function mountIntakeWorkspace(spaces?: GrantedSpace[], uploadAnswers: Answer[] = [], addPart?: (draft: string, file: File) => Promise<AddedReceiptPart>, dossier?: BusinessDataSource["dossier"], prepareReceipt?: BusinessDataSource["prepareReceipt"], overrides?: Partial<BusinessDataSource>) {
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const i18next = (await import("i18next")).default;
  const { I18nextProvider } = await import("react-i18next");
  const spanish = (await import("../../public/locales/es-419/common.json")).default;
  const { BusinessWorkspaceProvider, useBusiness } = await import("../../components/business-app/BusinessWorkspace");
  const { BusinessConsentTestProvider } = await import("../../components/business-app/business-consent-context");
  const { createFixtureBusinessDataSource } = await import("../../components/business-app/fixture-data");
  const BusinessHeader = (await import("../../components/business-app/foundation/BusinessHeader")).default;
  const { setChosenGrant } = await import("../../lib/business-grant");
  setChosenGrant(spaces ? spaces[1].grant_id : null);
  const i18n = i18next.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } }, interpolation: { escapeValue: false } });
  const fixture = createFixtureBusinessDataSource();
  const uploads: Upload[] = [];
  const { useToasts } = await import("../../components/business-app/foundation/toasts");
  const ReceiptDossierReview = dossier ? (await import("../../components/business-app/ReceiptDossierReview")).default : null;
  const { useRunReviewShortcut } = await import("../../components/business-app/BusinessReviewShortcuts");
  function TestPartDoor() {
    const { openReceiptPart } = useBusiness();
    const toast = useToasts()[0];
    const shortcut = useRunReviewShortcut();
    return <><button type="button" data-testid="test-part-door" onClick={() => openReceiptPart?.("draft-parts")} />
      <button type="button" data-testid="test-approve-shortcut" onClick={event => { event.currentTarget.dataset.ran = String(shortcut("approve")); }} />
      {toast ? <p data-testid="part-test-toast">{toast.text}{toast.action?.label}</p> : null}
      {ReceiptDossierReview ? <ReceiptDossierReview draftId="draft-parts" /> : null}</>;
  }
  const source = {
    ...fixture,
    ...overrides,
    ...(dossier ? { dossier } : {}),
    ...(prepareReceipt ? { prepareReceipt } : {}),
    ...(addPart ? { addPart, workspace: async () => {
      const answer = await fixture.workspace();
      return { ...answer, receipt_limits: { ...answer.receipt_limits,
        media_types: [...answer.receipt_limits.media_types, "text/plain"],
        part_media_types: ["application/pdf", "image/jpeg", "image/png"],
      } };
    } } : {}),
    ...(spaces ? { spaces: async () => spaces } : {}),
    uploadReceipt: async (file: File, consent: boolean, key: string, type?: "recibo" | "venta" | null, onProgress?: (sent: number, total: number) => void, grant?: string | null) => {
      uploads.push({ key, grant });
      if (!uploadAnswers.length) return fixture.uploadReceipt(file, consent, key, type, onProgress);
      if (uploadAnswers.shift() === "lost") throw new TypeError("Failed to fetch");
      // The sample upload plays out over a second of progress; a scripted answer lands at once.
      return { id: `rcpt-${key}`, channel: "web", filename: file.name, media_type: file.type, size_bytes: file.size, received_at: new Date().toISOString(), status: "saved", error_code: null, attention: null, preparable: true, enterable: true, expense_id: null, merchant: null, occurred_on: null, amount: null, currency: null, category_id: null, account_id: null } as ReceiptSummary;
    },
  };
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  await act(async () => {
    root.render(
      <I18nextProvider i18n={i18n}>
        <BusinessConsentTestProvider accepted>
          <BusinessWorkspaceProvider source={source as never}>
            {addPart ? <TestPartDoor /> : null}
            <BusinessHeader home={false} name={null} title="Bandeja" screen="inbox" />
          </BusinessWorkspaceProvider>
        </BusinessConsentTestProvider>
      </I18nextProvider>,
    );
  });
  const settle = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 25)); });
  for (let i = 0; i < 40 && !host.querySelector('[data-testid="business-primary-upload"]'); i += 1) await settle();
  const unmount = () => act(async () => root.unmount());
  const dialog = () => [...document.querySelectorAll<HTMLElement>('[role="dialog"]')].find((item) => item.textContent?.startsWith("Agregar")) ?? null;
  const button = (text: string) => [...document.querySelectorAll<HTMLButtonElement>("button")].find((item) => item.textContent === text || item.getAttribute("aria-label") === text);
  const openAgregar = async () => {
    await act(async () => host.querySelector<HTMLButtonElement>('[data-testid="business-primary-upload"]')!.click());
    for (let i = 0; i < 40 && !dialog()?.querySelector('input[type="file"]'); i += 1) await settle();
  };
  const openPart = async () => {
    await act(async () => host.querySelector<HTMLButtonElement>('[data-testid="test-part-door"]')?.click());
    for (let i = 0; i < 40 && !dialog()?.querySelector('input[type="file"]'); i += 1) await settle();
  };
  const closeAgregar = async () => {
    await act(async () => dialog()!.querySelector<HTMLButtonElement>('button[aria-label="Cerrar"]')!.click());
    await settle();
  };
  /** Every file of the open panel by its queue status. Saved files sit folded under their count, one "saved" each. */
  const uploadRows = () => {
    const shown = [...document.querySelectorAll<HTMLElement>('[data-testid="receipt-upload-row"]')].map((row) => row.dataset.status);
    const fold = document.querySelector('[data-testid="receipt-upload-saved-fold"]');
    const folded = fold && !fold.querySelector('[data-testid="receipt-upload-row"]') ? Number(/\d+/.exec(fold.textContent ?? "")?.[0] ?? 0) : 0;
    return [...shown, ...Array.from({ length: folded }, () => "saved")];
  };
  const retryFile = async (name: string) => {
    await act(async () => button(`Reintentar ${name}`)!.click());
    for (let i = 0; i < 40 && uploadRows().some((status) => status === "queued" || status === "uploading"); i += 1) await settle();
  };
  const review = () => document.querySelector<HTMLButtonElement>('[data-testid="receipt-intake-review"]');
  const reviewSaved = () => act(async () => review()!.click());
  const choose = (grant: string) => act(async () => { setChosenGrant(grant); await new Promise((resolve) => setTimeout(resolve, 50)); });
  /** Picks a file, and waits for its one upload attempt to answer. */
  const pickFile = async (name: string, lastModified = Date.now()) => {
    const input = document.querySelector<HTMLInputElement>('input[type="file"]:not([capture])')!;
    const transfer = new DataTransfer();
    transfer.items.add(new File(["recibo"], name, { type: "image/png", lastModified }));
    const before = uploads.length;
    await act(async () => { input.files = transfer.files; input.dispatchEvent(new Event("change", { bubbles: true })); });
    for (let i = 0; i < 40 && (uploads.length === before || uploadRows().some((status) => status === "queued" || status === "uploading")); i += 1) await settle();
  };
  return { uploads, dialog, button, openAgregar, openPart, closeAgregar, uploadRows, retryFile, review, reviewSaved, settle, choose, pickFile, unmount };
}
