# Cuadrao Business web app design

The founder locked the rules in this guide on October 18, 2026. They cover the
signed-in Business web app's core path: sign-in, Inicio, Bandeja, receipt detail,
month close and the 606/607 export. Other screens follow the same foundations
until they get their own sections. Read a rule as approved direction, not proof
that it is shipped.

The [website guide](../cuadrao-business/DESIGN.md) owns the landing pages. The
[native guide](../cuadrao/DESIGN.md) owns the locked colours and wins any
conflict with this guide. The edge-case rules below come from the
[Argus web guide](../argus/DESIGN.md). Product owns each screen's behavior rules
and adds them in the slot each screen section leaves for them.

## 1. Foundations

### Colour

Use the [locked colours](../cuadrao/DESIGN.md#locked-colours--october-18-2026)
and no others for these roles:

| Role | Value |
| --- | --- |
| Page background | `#F7F5EE` cream |
| Input border | `#7d8a84` |
| Aprobado | `#2f5a49` on `#e3ebe1` |
| Pendiente | `#735c14` on `#f2e8c9` |
| Necesita atención | `#9e2f39` on `#f6dfe0` |
| Destructive confirm button | `#9e2f39` with a white label |

Both appearances use the same hierarchy and semantic roles. Home inherits the
existing app dark canvas (`#141517`) and shared card surface (`#1f2225`). Embedded
setup uses that same card surface, white primary text, white at 70% for secondary
text and white at 12% for hairlines. Waiting uses `#f6e7c1`; attention uses
`#ec9aa0`. These inks always accompany a status label. Neutral surfaces stay
neutral; do not add green washes to instructions.

### Type

- Headings use Space Grotesk at weight 500, never bold. Body and controls use Inter.
- The app's scale is **16 body, 21 section title, 26 page title**. The
  golden-ratio display sizes (42 and 68) belong to the marketing site: in a
  dense money screen they push the numbers below the fold.
- Secondary text, status labels and the setup progress count use 14px. Do not
  shrink them at narrow widths. The progress ring remains 44px with tabular digits.
- The sidebar and Business menu share the same 40px neutral square business avatar
  with a 20px briefcase fallback. Keep the trigger and switching behavior unchanged.
- Business sidebar navigation and the current business name use Inter at 16px.
  The access label and count badges use 14px; the navigation rows remain 44px tall.
- Embedded setup and dossier previews inherit `--font-inter` and
  `--font-space-grotesk` from the app. Do not declare a font name that bypasses
  the loaded font tokens.
- Input text is at least 16px.
- Labels and headings wrap. They never truncate or clip.

### Numbers

The founder set these rules on October 20, 2026. Each rule has one owner in
the code, named after it, and every screen uses that owner.

- **Digits.** Every amount uses fixed-width (tabular) digits, so columns of
  amounts align. A column of amounts is right-aligned.
- **Exact.** Money is exact: integer minor units in the API, rendered without
  rounding or a float. Lists, rows and column totals always show the exact
  amount. Owner: `formatAmount` and `formatMoney` in `business-format.ts`.
- **Currency in the header.** A list of amounts in one currency names it once,
  in its header, on the total: "Por cobrar" over "RD$ 33,540.00". Its rows show
  the number only. A row in another currency shows its own symbol, such as "US$ 50.00".
  Totals in different currencies are never added together or converted: the
  header lists one total per currency, the header's currency first. Owner:
  `openItemsHeaderCurrency` in `business-month-close.ts`. A single amount with
  no header, such as a Bandeja row, keeps its symbol.
- **Whole units on Inicio.** Inicio's overview totals (Ingresos, Gastos,
  Resultado neto, ITBIS en ventas, ITBIS en compras) show whole currency units:
  "RD$ 1,444,210", "RD$ 41,830". No cents and no compact "mil" or "M" form.
  Rounding is half up from the decimal text, never through a float. Detail
  screens (Registros, Bandeja, invoices, a record) keep exact cents. A negative
  Resultado neto is a plain minus sign in the normal text color. ITBIS shows as
  those two totals, never a balance between them (Lucas, 2026-11-09). Owner:
  `formatMoney` with `{ decimals: 0 }` in `business-format.ts`.
- **Relative time when recent.** Under 7 days a time reads relative: "hace 15
  minutos", "ayer", "hace 3 días". From 7 days on it reads as a short date,
  "12 oct", with the year only when it is not this year: "24 dic 2025". Owner:
  `formatRelativeTime` for timestamps and `formatRelativeDay` for calendar days.
- **Unknown is "-".** An amount the system does not know shows a plain short
  dash ("-"), never the long one, never 0 or RD$0.00. A real zero shows as
  RD$0.00. A negative amount keeps its minus sign in front of the number, so a
  lone dash is never a sign. Owner: `UNKNOWN_VALUE` in `business-format.ts`.
- **Ocultar montos.** Every amount carries the `cuadrao-amount` class, so
  Ocultar montos hides it, headline figures included.

### Spacing, shape and depth

- Spacing follows the golden ratio from 8px: **8, 13, 21, 34, 55**. A gap
  inside a control is 8, between related items 13, between groups 21,
  between sections 34, around a page 55. Lucas set this on October 20, 2026;
  screens adopt it as each one is redesigned, not in one sweep.
- A split layout gives content about 62% and actions or details about 38%.
- Surfaces are flat. Separate them with colour contrast and hairlines, never
  decorative shadows.
- Corners come from one scale, Tailwind theme tokens in `web/app/globals.css`
  (Lucas, October 21, 2026). A guard test fails on any other corner in a
  Business file.

  | Token | Radius | For |
  | --- | --- | --- |
  | `rounded-mark` | 4px | chips (status, lateness, type), counts, key caps, skeleton lines, a focus outline on text |
  | `rounded-item` | 8px | inputs, menu items, rows, small tiles, blocks inside a surface |
  | `rounded-surface` | 16px | cards, sheets, popovers, menus, toasts |
  | `rounded-full` | pill | buttons, segmented controls, switches, the search field, avatars, dots, progress bars, the sheet handle |

- **Concentric.** An inner shape's radius is the outer radius minus the
  padding between them, rounded down to the scale. Below 4 it is 4 or square.
  When the padding is at least the outer radius, the curves do not meet and
  the inner shape keeps its own step. It is never rounder than its container.
  Controls stay pill wherever they sit.
- **Docked.** A sheet docked to the bottom of a phone rounds its top corners
  only. A full-height drawer touches the top, right and bottom edges, so it
  is square, with a hairline on its open side. A full page is square.
- **Focus.** The focus ring is an outline that follows the element's own
  radius, offset outward. Every focusable shape carries a radius, so no ring
  is square on a round control.

### Widths

Design and check each screen at the five widths of the Argus guide. Nothing
scrolls sideways at any width.

One fluid canvas holds every Business screen (Lucas, updated October 23, 2026).
It fills the available main area with 32px gutters from the tablet stop up.
When the sidebar collapses, the canvas's left edge follows it and the canvas
widens. Its right edge stays at the same gutter. The top bar spans the same
box, so search starts at the canvas's left edge and the actions end at its
right edge on every screen. There is no fixed maximum width on this outer
canvas. Inside it, Inicio and Registros fill the canvas, the Bandeja keeps
its 48rem list beside the record tray, and Negocio and other forms keep a
40rem column at its left. No screen moves the outer canvas. Owner:
`web/components/chat/workspace-canvas.ts`. Phones keep their 16px gutters.

| Name | Width |
| --- | --- |
| Mobile small | under 400px |
| Mobile | 400–720px |
| Tablet | 720–1024px |
| Desktop | 1024–1280px |
| Large | 1280px and up |

### Motion

Lucas set these on October 20, 2026:

1. **Fast.** Interface motion stays under 250ms. Only a sheet's drag release and
   the toast stack's spring run longer, because the hand or the stack drives them.
2. **Ease out.** Fast off the mark, gentle at the end. Never linear.
3. **No bounce on menus.** Overshoot reads as slow. Springs are for things the
   owner throws (a sheet, a toast).
4. **Grow from the source.** A menu or popover scales from the control that
   opened it (`transform-origin` on that edge).
5. **Reduced motion is a fade.** Never a flight. Loading placeholders stop.
6. **Composited only.** Animate `transform` and `opacity`. Never width, height,
   top or left on every frame.
7. **Toast.** The same spring enters from 16px below, with a 160ms fade.
   Leaving fades and drops 8px in 180ms; overflow pushes back in 220ms.
   Reduced motion fades without sliding.

## 2. Status

A record has one of three statuses: **Aprobado**, **Pendiente** or **Necesita
atención**. Show each as its word, its colour and a dot together, every time.
Colour alone never carries the status. A status that looks clickable has a 44px
target.

## 3. Components

### Setup guidance and permission explanations

The founder requested these clarifications during the workspace-guide review.
The preview demonstrates them; this section does not certify backend wiring.

- Neutral surfaces carry instructions, summaries and permission explanations.
  Do not use the approved/success green wash to make ordinary information stand
  out. Use heading size, spacing and a hairline for hierarchy. Green fills remain
  for primary actions and confirmed positive states. Amber means waiting; red
  means an error or attention is required. Always include a label, never color alone.
- Mark an optional task as Optional in its heading. A field can be required to
  perform that task without making the task compulsory. On a one-field invitation
  form, keep the email's required semantics and validate on submit; the task's
  Optional label and Skip for now action explain the choice without an asterisk.
- Skip for now preserves the draft and leaves the task unfinished. Show For later,
  never a completion check. Complete the collaborator-invitation step and advance
  the completion wheel once the invitation is confirmed created. Derive this from
  the existing pending or granted result, not a separate completion flag. Keep
  Pending acceptance visible while pending; the completed guide task does not
  imply acceptance, email delivery or granted access. Draft, sending and failed
  requests do not complete the step.
- Show the selected Business in 16px body type with a semibold name before the
  invitation fields. Use “Acceso” / “Access” consistently. Permission descriptions
  stay visible inside each access option, without a tooltip.
- The Business-menu invitation supports one or more people. Each row owns its
  email, access and send result. An owner can choose Owner, Admin, Editor or Viewer.
  A single existing Owner may invite another Owner; the invitation supplies that
  approval, and the recipient must still accept. Admins cannot grant Owner access.
  At least one active Owner must remain. These are intended product rules; the
  preview does not implement backend authorization or membership changes.
- Left-align the short-task dialog title and selected Business context. Use one
  editable recipient list with Email and Access column headings. A small Add action
  below the last recipient appends a blank row and moves focus to its email field.
  Align it to the email column’s right edge, above the footer divider.
  Start and reset with one blank row. Keep access descriptions in the role options.
  On phones, stack each email above its access selector and removal action.
- Keep title, business subtitle and fields close together. The subtitle explains
  collaboration in the selected Business; keep the business name at 16px semibold.
  Trash removes a recipient row; the top-right X closes the dialog.
- Validate nonempty emails on blur. A green outline/check means email format is
  valid and there is no known duplicate or pending-member conflict. Its accessible
  label says Email format valid; it never confirms an account, delivery or access.
  Empty untouched fields stay neutral. Editing a valid field removes its check
  until the next blur; after an error, validation updates while typing. Recompute
  all row feedback when an email changes or a row is removed, so duplicate feedback
  cannot stay stale. A failed send retains its error and has no green format check.
  This compact batch form keeps empty feedback collapsed; show errors beside their
  recipient and let the dialog or tray scroll. Do not reserve a blank error row for
  every person. This is the batch-form exception to the general Forms reserve rule.
- Every row owns its email and access; it can be edited or removed before sending.
  A single entered email sends directly. Ignore extra blank rows when nonempty rows
  exist; an entirely empty submission shows the required error on the first row.
  Invalid nonempty rows and case-insensitive duplicates block submission. Identify
  locally known pending invitations and members without inventing backend knowledge.
  Separate the footer with a subtle divider. Send and Retry fill its width, with
  green reserved for the primary action. The close X preserves the draft; omit
  a duplicate Cancel action. Keep Invite more and Done after full success.
- Configurar exposes the Acceso / Access tab at every width, retaining its existing
  route. The local development review shows collaborators first and pending invites
  separately. Use compact, unframed rows with a 32px avatar, readable email, a quiet
  borderless access trigger and neutral trash. The trigger reuses the invitation
  picker: descriptive floating options on desktop and a tray on phones, never a native
  select menu. Do not infer names from email addresses.
  Neutral row hover and focus replace per-row dividers; phones put controls below the
  identity, aligned right. Keep 44px action targets and explain protected controls
  through accessible help. Trash asks for confirmation. Pending invitations sit in a
  small, initially collapsed disclosure with their count and one top divider. Expanded
  rows retain access, pending acceptance, quiet Resend and cancel-invitation trash.
- The Access panel reuses the invitation modal and its business-scoped local history.
  Resend remains pending and never grants access. Cancellation/revocation replaces
  that person's local history with a tombstone, so stale guide snapshots cannot
  recreate access or block a later invitation. The earlier guide task stays complete.
  Self-removal/demotion and removing the last owner are blocked with an explanation.
  Only an owner may assign Owner. These preview controls do not enforce backend roles.
- Synthetic accepted-member fixtures are seeded once only for fixture-space. Other
  businesses receive no invented members. This panel is development-and-mock gated;
  the existing live access component and its API behavior remain unchanged.
  Historical since November 27, 2026: the last sentence no longer holds. The
  same panel draws the server's access list for a live Business. See
  [Business roles in Acceso](#business-roles-in-acceso-built-november-27-2026-2494-2501).
- Keep membership and access lists under Configurar in Business settings. The
  invitation dialog contains only the people being invited and their send results;
  do not add current-member or pending-invitation history disclosures here.
- The preview uses its signed-in member and confirmed local invitation history
  only to reject self-invites, known members and pending duplicates. Missing identity
  stays unknown. Production requires authoritative membership and invitation facts
  for validation; the preview does not manufacture members or assign default access.
- Sending prevents duplicate submission and keeps the recipient list visible.
  Successful rows become read-only with their access and Pending acceptance label.
  Failure stays beside the affected row. Retry sends only unsent rows and preserves
  earlier successes. Full success offers Invite more and Done. Invite more clears
  the batch; Done closes it and opens a fresh batch next time. Both preserve the
  known invitation history and the guide's completed invitation step.
- A created invitation completes the guide task, not acceptance. Track invitations,
  resend/cancel and later access changes in Business settings, outside this short
  task. Do not trap the invitation form in an acceptance-pending screen.
- The local preview simulates sending and stores only browser-local drafts/results.
  It never sends email or grants access. Its design-review failure fixture is a URL
  parameter, not a customer-facing control. Production must render authoritative
  invitation and membership results from the backend before this UI is enabled.
- Apply the same hierarchy, labels and validation behavior in EN and ES. Check both
  themes and phone/tablet/desktop widths. Do not reduce type to fit more content.

### Business roles in Acceso, built November 27, 2026 (#2494, #2501)

A Business has four roles. `ROLE_PERMISSIONS` in
`src/argus/domain/business/roles.py` is the one owner of what each role may do.
The web keeps no role table. It reads the person's `permissions` for the
selected Business from the server and draws only what they allow.

| Role (es-419) | Value | `read` | `prepare` | `approve` | `manage` | `download` | `export` | `assign_owner` |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Dueño | `owner` | Yes | Yes | Yes | Yes | Yes | Yes | Yes |
| Administrador | `admin` | Yes | Yes | Yes | Yes | Yes | Yes | No |
| Editor | `editor` | Yes | Yes | No | No | Yes | Yes | No |
| Lector | `viewer` | Yes | No | No | No | No | No | No |

The role names are the `workspace_setup_preview.permission_owner`,
`permission_admin`, `permission_editor` and `permission_viewer` keys. Each role
option shows its name and one line under it:

| Role | Line (es-419) | Key |
| --- | --- | --- |
| Dueño | "Acceso completo al negocio. Puede aceptar registros e invitar a otros dueños." | `workspace_setup_preview.permission_owner_detail` |
| Administrador | "Configura el negocio, gestiona colaboradores y acepta registros." | `workspace_setup_preview.permission_admin_detail` |
| Editor | "Agrega documentos y prepara registros. No puede aceptarlos ni administrar el negocio." | `workspace_setup_preview.permission_editor_detail` |
| Lector | "Consulta documentos y registros. No puede editarlos ni descargarlos." | `workspace_setup_preview.permission_viewer_detail` |

What a permission opens:

- `approve`: Aceptar, an edit of an accepted record, the Personal mark on an
  accepted record, and the switch for automatic reading.
- `manage`: the Acceso tab, giving, changing and removing the Administrador,
  Editor and Lector roles, every email the Business received, and the senders
  list. A person without `manage` reads only the mail sent from their own
  account address.
- `assign_owner`: giving the Dueño role, changing or removing a Dueño, and the
  Business chat.
- `prepare`: one of the three conditions to send documents by WhatsApp. See
  [WhatsApp](#whatsapp-built-november-27-2026-2495).

**The Acceso tab.** [Negocio](#negocio) shows the tab "Acceso"
(`business.settings.tab_equipo`) only to a person with `manage`. Owner:
`web/app/design-workspace/BusinessAccessPreview.tsx`. With a live Business it
draws the server's access list. With sample data it keeps the local sketch
described above, which grants nothing.

- The list has no heading. The button "Invita a colaboradores"
  (`workspace_setup_preview.batch_title`) sits above it on the right. A row is
  a 32px avatar, the email, the role and a trash button. The person's own row
  says "Tú" (`workspace_setup_preview.access_you`).
- Pending invitations follow the people under "Invitaciones pendientes" with
  their count. They stay listed after every change.
- After a role change, a removal, a cancelled invitation or a resend, a toast
  says what changed (`workspace_setup_preview.access_role_saved`,
  `access_remove_saved`, `access_cancel_saved`, `access_resend_saved`).
- Every row gives the role the same 144px column, so the roles line up.
- The role picker offers only the roles the person may give. Dueño needs
  `assign_owner`. Administrador, Editor and Lector need `manage`. Owner:
  `accessRoleOptions` in `businessAccessPreviewState.ts`.
- A row whose role the person cannot give shows the role as text, with no
  picker. An Administrador sees a Dueño this way, and that row's trash is
  disabled.
- The person's own row has a disabled picker and a disabled trash. The server
  also refuses a change of one's own role and the removal of one's own access.
- The server refuses to remove or demote the last Dueño.
- A promotion to Administrador or to Dueño needs that person's acceptance, so
  the server makes it an invitation. The card says "Invitación creada. Todavía
  no tiene acceso; falta que acepte la invitación."
  (`workspace_setup_preview.invite_pending_detail`).
- The trash opens the alert "¿Quitar el acceso a {{email}}?"
  (`workspace_setup_preview.access_remove_title`), which confirms with "Quitar
  acceso" (`workspace_setup_preview.access_remove`).
- After every change the card reads the access list again from the server.
- A failed read says "No pudimos cargar el acceso. Inténtalo de nuevo."
  (`business_access.error`) with its reference and Reintentar. When the server
  answers 403 or 404, the card says "Este negocio no está disponible con tu
  acceso actual." (`business.lifecycle.errors.business_unavailable`) and has no
  Reintentar.
- The invitation form offers the same role options and starts each row on
  Lector. Invitations get their own section when they ship.

**Words that name a role.**

- The dossier tells a person who can prepare and cannot accept: "Puedes
  revisar y preparar este recibo. Lo acepta el dueño o un administrador."
  (`business.dossier.prepare_only`).
- The access banner reads "Ahora tienes acceso a {{name}} · {{role}}."
  (`business.switcher.access_line`), with the role name from the keys above.

### Guide readiness and progress

- Setup lives in a small card at the foot of the sidebar, just above the Cuadrao
  mark: the ring, "Configurar negocio" and the steps left. Only someone who may
  manage the Business sees it, only while a required step remains, for the selected
  Business; it leaves when the last required step is done, with no dismiss. It opens
  the setup dossier and stays highlighted while the dossier is open. Phones have no
  setup entry in the pilot. Readiness never depends on finishing invoicing,
  uploading a document or inviting another person.
- A compact neutral progress ring shows `n / n` in its center. It counts confirmed
  guide outcomes, including workspace creation; it does not measure readiness.
  Keep it visible when collapsed. Give screen readers a translated description
  of completed guide actions. Do not add another progress bar or percentage.
- Optional steps sit under one "Opcional" label, after the open required steps.
  An invitation that was created counts as complete even while acceptance is pending;
  the owner has finished the guide action.
- Finished steps sit last in the dossier as muted cards with a check.
- Each step is a card: its icon and title on one line, its description below.
- The dossier is the side panel, a full sheet on a phone, with no header bar: a
  close X at the top right, a large centered ring with the completed and total step counts, the centered
  title "Configurar negocio" and one lead line, then the step cards. On the closed
  rail the sidebar card is the ring alone, named "Configurar negocio, n de n pasos
  listos" for screen readers.
- The steps, which are required and whether each is done come only from
  `GET /business/setup`. A step whose feature is off is not sent and not shown.

### Workspace forms and recovery

These decisions apply to every workspace-guide step and its Business dossier.
They extend Forms below, including email aliases, authorized senders and invoicing.

- Use the signup field pattern. Labels remain above populated inputs. Saved data
  stays editable in the same input. Remove introductions that only repeat labels.
  Keep one contextual group at a time. Do not split two related fields into a wizard.
- Inputs and primary form actions use 16px text. Labels use 15px and feedback uses
  14px. Input rows are at least 48px tall. Buttons, suggestions, radios and checkbox
  rows have targets at least 44px tall. Stack actions when their labels need room.
- Share the field, feedback and action styles across steps. Extra blank margins
  must not add a second error reserve. Reserve the tallest translated feedback
  message at the current width, including radio-group and availability errors.
- Check only the current step on Continue. An invalid submission keeps the step
  open, displays an inline repair message, and focuses the first invalid control.
  Do not disable Continue merely because a user has not yet filled the fields.
- Save drafts through Back, collapse, close and refresh. A draft is not a committed
  change. Save or Continue applies it. Cancel leaves the saved value unchanged.
- Completion does not lock editing. A completed workspace step opens its current
  name and country. Edit name changes the display name of the same workspace.
  Keep the completion count. Do not create another workspace or change its legal
  name, country, email alias, documents or access. Business settings owns this edit
  after the guide is dismissed. Use existing edit permissions when wired.
- Initial creation needs name and country only. Country has no silent default.
  Preserve an explicit saved choice. Treat it as declared operating country, not
  verified tax jurisdiction. Unresolved fiscal conflicts require review before
  invoicing activation, while basic use remains available. Backend enforcement,
  country-change permissions and audit rules belong to the integration checkpoint.
- The server names the countries a new Business can choose. With one country
  offered, creation shows it as a read-only row with the country's name: no
  pick and no pencil, the same row Perfil uses for País de operación. With
  several, creation keeps the pick and its no-default rule.
- Known invitations show the existing Business and granted access. Do not ask the
  invitee to recreate its details. Optional tasks can be deferred without a check.

### Help tooltips and disclosures

- A tooltip adds one short explanation. For a fixed permission summary, it states
  the limits. Keep the destination and permission being granted visible in the form.
- Use the shared Tooltip visual pattern with a neutral surface, fine border and
  readable text in both themes. An info icon has a 44px button target, an accessible
  name and an associated tooltip. It does not navigate or open a dossier.
- Show help on hover, keyboard focus or tap. Escape and outside interaction dismiss
  it without closing the parent form. Keep focus on the trigger after Escape.
  Users can move the pointer into the tooltip to read it. Keep it within the visible
  screen and out of document flow, so opening help does not move fields or actions.
- Use a disclosure for several sentences, technical dates or manual instructions.
  Disclosures may contain actions and fields. Tooltips contain no interactive
  controls and never hold required instructions, errors, consent or destructive
  consequences. Do not replace useful help with an unexplained icon.
- Do not use native title attributes for help copy. Keep iframe accessibility titles
  accurate. Production integration must reuse the shared Tooltip and FormField
  components; the local HTML preview demonstrates behavior only. Confirm touch
  activation and hover persistence before adopting the shared tooltip unchanged.
- Check every form in English and Spanish, both themes, and phone, tablet and
  desktop layouts. Long feedback must wrap without clipping or horizontal scrolling.
  Use normal text sizes and one page or sheet scroll area.

### Selection controls

- Dropdown pickers use the existing menu surface: 16px corners, a fine border,
  neutral light/dark surfaces and 44px rows. Use listbox/option semantics for
  selection, a visible selected check, keyboard navigation, Escape and outside
  dismissal. Match the action menu visually without treating values as actions.
- Checkboxes use rounded square corners, never sharp squares. The native input
  and its label form one clickable row at least 44px tall. Space toggles the
  focused checkbox; focus stays visible. Keep the input's checked semantics.
- A parent checkbox derives its checked, empty or mixed state from its children.
  Set the native `indeterminate` property and `aria-checked="mixed"` together.
  Clicking mixed selects all; clicking all clears. In searchable lists it applies
  to visible matches only and preserves hidden selections, explained beside the
  control. With no matches, disable the parent and leave it unchecked.
- A checkbox edits a draft. Save or Continue applies the choice. Keep draft
  recovery separate from a committed setting or confirmation. Immediate settings
  use a switch when that behavior is appropriate.
- Preview scenario controls belong outside customer forms, behind explicit
  preview controls. Fixtures remain identified as sample data. Do not expose
  backend state selectors as customer choices.

### One receiving address across Business surfaces

- The setup guide, Agregar menu, upload dossier and Business email settings use
  the same Business receiving-address source. Reuse BusinessEmailAddress and
  CopyButton rather than creating another address or availability model.
- If an address exists, show it and Copy. If none exists, use the existing
  Get a receiving address action and its loading/error states. Custom aliases and
  renaming are unresolved capabilities, not promised setup requirements.
- Automatic reading remains a separate Business setting across all intake channels.
  Opening Email must not create a separate consent step.
- A document task completes only after a received-document result. Opening upload,
  copying an address or linking a phone does not complete it. Review-only fixtures
  may demonstrate receipt completion; they must be isolated and labelled.
- Preview navigation belongs to its own tab and surface. Shared saved facts may
  update without replacing the open step; refresh restores that tab's navigation.

### Business context in setup

- The sidebar establishes the active Business. Do not repeat its name in routine
  setup steps, document method selection, email setup or the invoicing guide.
- Keep the destination visible when linking a WhatsApp sender or inviting someone.
  A separate Business dossier may identify the Business once in its header.
  Historical for WhatsApp since November 27, 2026: a number links to the
  person, not to one Business, and the panel names no destination. See
  [WhatsApp](#whatsapp-built-november-27-2026-2495).

### Invoicing entry and saved setup

- Home offers path cards, not an activation switch. Existing issuer and getting
  started open distinct journeys in the Business dossier. Keep the main Home guide
  compact: current status and Continue setup after a path starts.
- Show one next action and one contextual step at a time. Reuse saved Business
  details in the standard labelled, prefilled inputs used by signup. Do not turn
  saved fields into separate edit disclosures.
  Back and closing preserve progress. Basic app use does not depend on completion.
- Keep registry match, user confirmation, authority to act and invoicing activation
  separate. Saving details never claims activation. Legal name does not overwrite
  the workspace display name. Source dates belong in a details disclosure.
- Awaiting review and active each show their status and saved details in one
  dossier view. Do not make View summary and Back cycle between two read-only
  screens. Home uses View setup for these states, not Continue setup. A primary
  action is present only when there is a next task to perform.
- Render service-owned activation states. Instructions use neutral surfaces;
  waiting uses an explicit amber status, and active requires a confirmed result.
  Preview fixtures are identified and their controls stay outside customer forms.

### Seven states

Every component defines seven states: default, hover, focus, pressed, disabled,
loading and error. A disabled control shows why it is disabled next to it.

### Forms

One owner builds every field: `web/components/ui/FormField.tsx` (field styles in
`web/components/ui/form-field.ts`, password rules in `web/lib/password-strength.ts`).
Use it; never restyle a field by hand (Lucas, October 21, 2026).

- Every field has an associated, visible label above it. The label stays when
  the field is focused, filled or autofilled. Placeholders are examples only.
  Floating labels are not the Business default. Make required fields clear.
- A field stays quiet while the owner first types. Check a nonempty value on blur.
  An empty field stays quiet until submit. Once a field has an error, recheck it
  while typing and clear the error as soon as it is fixed. Editing another field
  does not clear it. Submit checks every required field.
- An error has a colour, an icon and a short repair message. Associate the message
  with the input and set `aria-invalid`. The focus ring remains visible over an
  error state. It has at least 3:1 contrast against its adjacent surface.
- Reserve space for feedback at the current width and language. One line is only
  enough when every possible message fits. `reserveMessages` measures the wrapped
  messages without exposing hidden copies to screen readers. Never clip an error.
- Long forms use a summary after a failed submit, with links to broken fields.
  Short signup and sign-in forms use inline feedback and focus the first invalid
  input after its message renders. Do not repeat these errors in a top banner.
  Keep a form-level alert for request failures that no field alone can explain.
  Never use browser validation pop-ups. Do not focus an input on page load and
  open the mobile keyboard before the owner chooses a field.
- Show success only when a useful check has completed. A valid email format may
  get a small check inside the field and a message stating what was checked.
  It does not mean the address exists, belongs to the owner or is verified.
  An edit revokes the check until validation runs again. Do not mark optional
  names or a sign-in password as verified.
- Autofill matches the field surface in both themes and keeps text readable.
  Preserve autocomplete purposes and password-manager support. Codes such as an
  RNC are text with `inputMode="numeric"`, never `type="number"`.
- New passwords show a live checklist and a strength estimate with a word, such
  as Débil, Casi lista or Fuerte. Separate the required minimum from advice about
  predictable words and patterns. The estimate is coaching, never a guarantee
  about entropy or cracking time. Existing sign-in passwords have no meter or
  new-password minimum. The server remains the authority on acceptance.
- Keep paste enabled, use the shared visibility control, set `passwordrules`
  for new passwords and do not add a confirmation field. Auth entry retains
  the eye and eyelash icons chosen by Lucas. Only activating that control changes
  visibility. Eye activation focuses the password input, then changes its type.
  Focusing or typing in the field never changes visibility. Verify the rendered
  masking in the target browser, not only the input type and icon state.
- While submitting, preserve values and show one spinner in the submit button.
  Mark the form busy and make its inputs read-only with readable text. Disable
  competing actions with a visible explanation from the loading button. Guard
  repeat click and Enter events synchronously. A late result must not replace a
  different auth mode. Show an input spinner only for a real check of that input.
- Disabled fields use a muted surface and readable text, not reduced opacity
  alone. Read-only and disabled are different states. A read-only field remains
  focusable; a disabled action cannot run.
- Keep server error codes in state and translate their messages when rendering.
  Language changes update visible feedback. Clear obsolete request errors on
  credential edits or a mode change, preserve entered values after failure, and
  offer the next useful action. Never reveal account existence unless the
  existing authentication contract explicitly permits that response.
- Buttons state the next action without unsupported promises. Auth sign-in uses
  Continuar / Continue. Signup keeps its approved action copy. No claim that an
  account is free is added by the form.

**Edit in place** (Lucas, November 11, 2026). Historical for the record dossier
since November 23, 2026: `dossier/DossierParts.tsx` owns its rows, as
[Receipt detail](#receipt-detail) says. This note still holds for Perfil. One owner draws the actions:
`web/components/business-app/ReceiptEditRow.tsx`, around the field from
`web/components/business-app/ReceiptFactEditor.tsx`. Any later in-place editor
reuses it, including Perfil (`web/components/sidebar/ProfileNameFields.tsx`).
Save (check) and cancel (cross) sit on the field's
line, to its right. Cancel takes the pencil's column, so the row keeps its
height and the field does not move. Only when the field and both actions cannot
fit at the current width do they wrap to a line below, aligned right to that
column. Each action keeps a 44px target and an accessible name. Enter saves.
Escape cancels and returns focus to the pencil.

### Auth entry

These decisions cover the initial signup and sign-in screens. Confirmation,
recovery and later onboarding keep their own contracts.

- Desktop uses a 50/50 split from 1280px. The logo is centred on the left and the
  form is on the right. Both auth modes use the same layout. First and last name
  share a row from 768px and stack on small screens; both remain optional.
  Keep their labels clean, above the inputs. Identify the optional name row once
  with a quiet note associated with that group. Remove required-field legends
  and visual asterisks; email and password retain native `required` semantics
  (Lucas, October 22, 2026). Signup can be taller than sign-in. Keep the same
  width, padding and visual treatment without adding filler to equalize heights.
  Anchor the desktop hero and card to a common starting position so interaction
  does not recenter the whole column. On tall desktop viewports, lower this
  starting position with the viewport height instead of capping it near the top.
  From 768px through 1279px, use one centred column with a 576px form cap and
  a smaller logo. Below 768px, preserve the existing mobile layout. In desktop
  windows up to 800px tall, reduce the top space and hero size while preserving
  input sizes, readable text and natural vertical scrolling. Keep the hero's
  reserved height stable across auth modes within each layout.
- Auth inputs use the card surface in both themes. The shared field surface token
  keeps other screens unchanged; white is not an accessibility requirement.
- Signup reveals the minimum and advice when the password receives focus. The
  meter starts reporting strength as text is entered. Keep coaching open after
  engagement so it does not repeatedly expand and collapse during edits. A
  filled or invalid password also reveals help. This is an intentional expansion
  on interaction, not space reserved on arrival. Other shared-field consumers
  retain their existing coaching behavior.
- The compact system, light and dark controls stay at the top-right. Language
  stays below the card. The mobile layout remains stacked without the split
  background. Field accessibility and feedback rules apply at every width.
- The background uses the approved cream and pine tokens. The desktop gradient
  fades from left to right into the solid form side, with separate light and
  dark strengths. Approved strengths are 12% for light and 10% for dark; these are design choices,
  not separate palette colours.
- Hero copy responds to language and auth mode. Form titles remain clear and
  separate. Locale files own the words. Only the hero uses the shared typewriter,
  once on display or an intentional language or mode change. Typing in a field
  does not restart it. Reduced motion shows the whole phrase immediately.
- Reserve the hero's final size and expose the complete phrase to screen readers
  without announcing each character. The animation never delays the form.
- Verify both languages, themes and auth modes at desktop and mobile widths.
  Include keyboard focus, wrapped errors, zoom, autofill, retries, duplicate
  submits and delayed responses. Shared field changes also check signed-in
  consumers. Local design acceptance does not authorize integration.

### Delete confirmations

- Ask a specific question that names the record.
- Say what actually happens. Promise only the recovery that exists.
- Cancel is an outlined button. The confirm button uses `#9e2f39`.
- The confirm button works once. While the delete runs, a second press does nothing.
- Trap focus in the dialog. Escape and the backdrop cancel. When the dialog
  closes, focus returns to the control that opened it.

### Sheets and alerts

Lucas set these rules on October 20, 2026. Every overlay is one of two
containers, chosen by what the owner is doing:

- **Sheet** for work done while the page stays in view: a form, a picker, a
  list, a record's details. `AdaptivePanel` owns it.
- **Alert** for a full stop: deleting, closing a month, anything that cannot be
  undone. `ConfirmDialog` owns it. It is centred with a scrim at every width.
  A delete confirms in `#9e2f39`; a full stop that removes nothing confirms in
  the brand green.

Sheet rules:

1. **Snap points.** Below 1024px a sheet is a bottom sheet that rests at peek
   (a summary), half (a form) or full (long content), never in between. Each
   sheet names the snaps it allows. Let go between two and it springs to the
   nearest. Menus, pickers and dialogs that become sheets hug their content
   and rest on no snap. A menu or a picker stops at 70% of the screen. A
   dialog that becomes a sheet is as tall as its content and grows with it up
   to the full snap, 94% of the screen; past that the title and the actions
   stay in place and the body scrolls (Lucas, November 27, 2026).
2. **Speed before distance.** A quick downward flick closes a sheet from any
   height; a quick upward flick lifts it one snap. A slow drag closes it only
   below half of its lowest snap.
3. **Side drawer on desktop.** From 1024px a sheet is a drawer on the right,
   at least 320px and at most 40% of the screen wide. No blur and no dimming:
   the drawer lies over the page without moving it, and a click beside it
   closes it.
4. **One sheet at a time.** Opening something from inside a sheet replaces it
   and shows a back arrow that returns to it. One sheet, one swipe to leave.
5. **Flat.** No blur, no shadow. Edges are hairlines and corners are
   `rounded-surface`, flat on the docked side.

Which container, screen by screen (Lucas, October 20, 2026):

- **Pages:** Inicio, Bandeja, Registros, Novedades, Acceso.
- **Record tray:** a receipt, draft, email or expense opens beside its list on
  desktop, without a scrim, so another row can be opened straight away. On a
  phone it is a full page with a way back. The desktop record tray remains
  non-modal.
- **Sheets:** Agregar, lists, and a form a person works in for a while. A form
  that is one short task is a centered dialog (#1775).
- **Window:** Ajustes, the person's own settings (Lucas, November 2, 2026).
  This reverses settings as sheets for user settings only; Business settings
  stay on Negocio. See [Ajustes](#ajustes-approved-november-2-2026).
- **Centered dialog, sheet on a phone:** Comentarios, Exportar registros
  (Lucas, November 8, 2026), Cerrar negocio, Traspasar negocio, and the RNC's
  own step and «Cambiar imagen» on [Negocio](#negocio) (Lucas, December 6,
  2026), and Agregar cliente in Facturación (#3061). The phone sheet hugs its
  content, as rule 1 says.
- **Popovers:** pickers (a date, a month, a menu, the period's Personalizado
  range, which opens under its segment and in a sheet on a phone).
- **Alerts:** closing a month, deleting, removing someone's access.

### Ajustes, approved November 2, 2026

The account menu's **Ajustes** row opens one window that holds every account
setting. Owner: `components/settings/SettingsWindow.tsx`.

- **Desktop:** centered over a scrim, 860px wide and a fixed height, so it never
  resizes between sections. A short section list on the left, grouped as
  Preferencias and Controles de datos; the chosen section on the right with its
  title and the X. Choosing a section changes the pane in place: nothing stacks
  and there is no back chain. Up and Down walk the list. Términos and Privacidad
  sit at the foot of the list.
- **Phone:** a full screen. The list comes first, with a back arrow that closes
  Ajustes; a section replaces the list with its own back arrow. Escape and
  system back go one level.
- A one-choice setting (Apariencia, Idioma de la app, País y moneda, Barra
  lateral) is a section, and a pick applies at once and keeps the window open.
  Apariencia and Barra lateral show each choice as a small drawing of the app.
  Interruptores con palabras lives in Apariencia.
- Controles de datos ends with one **Cuenta** section (Lucas, November 20,
  2026, #1495). See [Cuenta](#cuenta-approved-november-20-2026).
- Business does not list Borrados recientemente.
- Focus starts on the chosen section and returns to the account button on close.
- Panels draw through `SettingsSurface`: the window's pane inside Ajustes, the
  shared sheet anywhere else.
- The account sheet on a phone is titled with the person's name, so it never
  repeats Ajustes.

**Perfil** (Lucas, November 3, 2026) is its own centered dialog from the
account menu. It shows the avatar, the name and the email, then two names, each
edited in place with a pencil, a check and a cross: Nombre, which the team sees
on access and record history, and ¿Cómo quieres que te llamemos?, which the
Home greeting uses. Each has a one-line hint under it. Escape cancels an open
edit before it closes Perfil. Perfil shows no handle and no language shortcut;
Idioma de la app lives in Ajustes.

#### Cuenta, approved November 20, 2026

Owner: `components/settings/AccountSettings.tsx`, with its confirmation in
`AccountDeletionConfirm.tsx`. The locked boards are "Ajustes · Cuenta" on the
Cuadrao Design Mocks canvas (version 156). Three groups share one 16px text
edge and 24px between them, with a cream fill (`#1f2225` in dark) and no border:

- The account: the 56px avatar, the name, the email and a secondary Cerrar
  sesión. On a phone the button stacks under them at full width.
- Seguridad: the whole two-line row opens `/account/security`, with the
  leave arrow at its end.
- Eliminar cuenta, last, with a red heading and no "Zona de peligro" label.

Opening Cuenta asks the server (`GET /account/deletion`) and draws only its
answer. Allowed: the one-line note beside an enabled Eliminar cuenta. Blocked
by Businesses the person owns: the heading row carries "N negocios por
resolver" at the right, one line says each needs another owner or to close,
and each Business is a 44px row with its name and a chevron that selects that
Business and opens its Negocio settings. Past three rows, one "Ver los N
negocios" row opens the rest in place and becomes "Ver menos". There is no
delete button while anything blocks. With transfer and close off, the one
button is a secondary "Solicitar eliminación" under the list, bottom right on
desktop and full width on a phone; it files one support request
(`POST /account/deletion/request`) and its result replaces it. A failed read
shows its reference and Reintentar.

Eliminar cuenta opens the confirmation in the pane, not an alert: the header
gets the step title and an arrow back, the body says what is deleted and when
it finishes, and the footer pairs Cancelar (default focus) and the filled red
Eliminar cuenta at one width. No typed confirmation and no email promise.
After confirming, the command's answer replaces the buttons and the arrow goes
away. A closed Business inside its reopen window is a warning there, never a
block.

Rows take hover black 4% (white 5% in dark), pressed black 8% (white 10%) and
an inset focus ring. Secondary and both red buttons darken while pressed.

#### WhatsApp, built November 27, 2026 (#2495)

Owner: `components/settings/WhatsAppLinkModal.tsx`. A person links their own
phone number here. The link belongs to the person, not to one Business, so the
panel is the same whichever Business is selected.

- `SETTINGS_WINDOW_ORDER` lists WhatsApp after Barra lateral. Ajustes shows it
  only when the profile (`GET /me`) says `whatsapp_settings: true`, so the
  section is listed when the window opens.
- The server says true when WhatsApp receiving is on and the person has a linked
  number, a held file, or `prepare` in at least one Business. Otherwise
  Ajustes lists no WhatsApp section and `GET /whatsapp/link` answers 404. A 404
  while the panel is open closes the panel, with no error.
- The setup step "Conecta WhatsApp" (`business.home_setup.steps.whatsapp.title`)
  opens the same panel in place of the setup dossier.
- Agregar documentos has a WhatsApp row in "También puedes enviarlos" only
  when the server says WhatsApp is available for this person in this Business
  (`receiving_channels.whatsapp.available`). Locked December 5, 2026 (#2715).
  Owner: `WhatsAppWay` in `components/business-app/ReceiptIntakeDialog.tsx`.
  - With a linked number it is a plain row, like the email row: "Envíalos por
    WhatsApp" (`business.intake.whatsapp_way`) over "Número que termina en
    {{last4}}" (`linked`). It has no chevron and no button.
  - With no linked number the whole row is a button with a chevron, like the
    camera row: the setup step's title over its body, "Envía documentos desde
    tu teléfono." It opens the same panel in place of the dialog. Closing the
    panel returns to the dialog.
  - The server states the person's link in `receiving_channels.whatsapp.linked`
    and `last4`.
- A link or an unlink announces `WHATSAPP_LINK_CHANGED`
  (`components/business-app/workspace-changes.ts`). The workspace and the setup
  steps answer again, so the Agregar row and the setup step change with no
  reload.
- The panel is titled "WhatsApp" (`settings.whatsapp.title`) and draws through
  `SettingsSurface`.

The panel shows one state at a time. All keys below are under
`settings.whatsapp` unless the row names another.

| State | Body | Actions |
| --- | --- | --- |
| Loading | "Leyendo tu vínculo…" (`loading`) | None |
| Ready | The channel icon, "Envía tus documentos por WhatsApp" (`intro_title`), the `intro_body` and `intro_held` lines, and a box with the consent notice | Primary "Vincular mi WhatsApp" (`link_phone`) |
| Setup needed | The icon, `intro_title` and `intro_body`. An info box with "Completa el RNC y activa la lectura automática en un negocio" (`setup_title`) and `setup_body`. A numbered list of two steps: "Agrega el RNC o la cédula" and "Activar lectura de documentos", the titles of the setup steps `fiscal_identity` and `receipt_reading` | Primary "Configurar negocio" (`business.switcher.settings`), which closes the panel and opens Negocio on Perfil |
| Waiting | The code, as described below | "Cancelar" (`cancel`) |
| Expired | A box with "El código venció" (`expired_title`) and `expired_body`. From the tablet stop up, the QR code faded under a clock. "Este mensaje ya no sirve." (`expired_message`) over the message, struck through, with no copy button | Primary "Obtener otro código" (`new_code`) and "Cancelar" |
| Linked | A box with "Número que termina en {{last4}}" (`linked`) and when it was linked (`linked_relative` or `linked_date`) | Secondary "Desvincular número" (`unlink`) |

**Setup needed.** The person has no Business that can receive. A Business can
receive when the person has `prepare` in it, it has an RNC or a cédula, and
automatic reading is on. `eligible_businesses` in
`src/argus/domain/ingestion/whatsapp/senders.py` is the one owner of that rule.
The web reads the server's `receiving_businesses` list and its
`whatsapp_setup_required` refusal. It checks no role itself.

**The consent notice.** The server owns the notice and its token
(`LINK_DISCLOSURES` in `src/argus/domain/ingestion/whatsapp/ai_consent.py`),
in the app's language. The web holds no copy of it. "Vincular mi WhatsApp" is
disabled until both arrive, and it sends the token back. When the notice
changed in between, the panel says "La permisión cambió desde la última vez.
Lee el texto de nuevo y vuelve a intentarlo." (`problem_stale`) and reads the
notice again.

**Waiting.** A code lasts 10 minutes (`CODE_TTL` in `whatsapp/intake.py`).

- From the tablet stop up: the heading "Escanea el código con tu teléfono"
  (`scan_title`), the 148px QR code, and three numbered steps (`scan_camera`,
  `scan_send`, `scan_return`). The footer asks "¿Tienes WhatsApp en esta
  computadora?" (`desktop_prompt`) beside a secondary "Abrir WhatsApp" (`open`).
- On a phone: the heading "Envía el código por WhatsApp" (`mobile_title`), the
  `mobile_steps` line and a full-width primary "Abrir WhatsApp". There is no QR
  code.
- The QR code and "Abrir WhatsApp" show only when the server sends the link.
- At every width: a spinner with "Esperando tu mensaje…" (`waiting`) and the
  countdown "Vence en {{time}}" (`expires_in`) in minutes and seconds. Under
  them, the `send_steps` line and the message in a monospace box with a copy
  button named "Copiar código" (`copy_code`). Owner of the button:
  `components/settings/CopyCodeButton.tsx`.
- The panel reads the link every 3 seconds and changes to Linked by itself.
  When the countdown ends it reads once more, then shows Expired.

**Unlinking.** "Desvincular número" asks in a `ConfirmDialog`. Its title is
`unlink_title` with the last 4 digits. Its body is the `unlink_empty` line, or
the list `unlink_stop`, `unlink_held`, `unlink_reading` and
`unlink_no_message` when files are held. The buttons are "Desvincular" and
"Cancelar" (`cancel`). After the unlink the panel reads the link again.

**Problems.** A problem is one inline alert line above the body, never a
toast. More than 5 codes in 10 minutes gets "Demasiados códigos. Espera unos
minutos e inténtalo de nuevo." (`problem_rate_limited`) with "Obtener otro
código" and "Cancelar". Any other failure gets "No pudimos conectar con
WhatsApp. Inténtalo de nuevo." (`problem_failed`).

### Dossier gradient, approved October 24, 2026

All web desktop dossiers use the same static pine gradient, including profile
forms and record trays. The shared `AdaptivePanel` desktop drawer owns it through
[`adaptive-panel.module.css`](../../../web/components/ui/adaptive-panel.module.css).
Individual dossiers do not define their own gradient.

- The gradient uses `--cuadrao-green`, which supplies the correct green for each
  theme. Its strength is 8% in light mode and 6% in dark mode.
- The color starts at the bottom edge and fades to transparent 25% of the way
  up the panel. The existing panel background remains underneath.
- The gradient stays anchored to the panel while its content scrolls. It has no
  animation and does not indicate loading, recording, success, or progress.
- Fields, validation, buttons, spacing, and scrolling keep their existing rules.
  The gradient does not move actions or add empty space below a form.
- Phone sheets and narrow-screen record pages remain plain. Centered dialogs
  and popovers do not inherit this treatment.
- Sign-in and signup keep their separate horizontal gradient and approved
  12% light and 10% dark strengths. Dossiers use the softer values above.

Visual checks cover light and dark desktop dossiers, a long scrolling record,
and a narrow phone layout. The gradient must not reduce text or control clarity.

### Shell baseline, approved October 23, 2026

This is the expected Business shell behavior for all current and future screens.
The rules in [Widths](#widths) and [Sidebar and account](#sidebar-and-account)
are one contract, including when a record tray is open.

- Collapsing the left rail moves the canvas's left edge and gives the canvas
  more width. Its right edge stays anchored to the same gutter. Expanding the
  rail reverses this without sliding the whole surface sideways.
- An open desktop record tray stays attached to the browser's right edge.
  Changing the left rail does not move or resize that tray. The canvas keeps
  its gutter beside the tray and adapts in the remaining space.
- On narrow screens, record details use the existing full-page layout with
  Back. Navigation stays usable and content scrolls vertically without
  sideways overflow.
- Light and dark themes use the same geometry and interactions. Hover labels
  do not expand the rail. Settings and the toggle share one saved desktop mode.

Future Home, onboarding and record work must preserve this baseline. A change
requires Lucas's explicit design approval; integration must not silently
replace it. This design approval does not authorize release or handoff.

Regression coverage lives in `business-canvas.dom.test.tsx`,
`business-sidebar-rail.dom.test.tsx`, `business-sidebar-shell.dom.test.tsx`,
`mobile-shell-layout.test.tsx` and `sidebar-mode-state.test.ts` under
`web/__tests__/`. Browser checks must also cover the open tray, both rail modes,
both themes and narrow viewports; DOM tests alone do not prove pixel geometry.

### Page heading, updated November 8, 2026

Bandeja, Registros, Facturación and Actividad keep their page titles without a
supporting sentence or intro icon. This replaces the October 27 intro rule for
those four screens. Negocio (Configurar negocio) keeps its title, sentence and
briefcase icon. Nested sections, trays and dialogs have no intro sentence.

- **Desktop and tablet:** the top bar holds the title. Screens without a sentence
  keep the 80px bar. Search and the existing actions stay beside the title.
  Negocio's sentence stays 4px below its title; its bar, fade and content offset
  grow to fit that group plus 21px above and below. Negocio has no Agregar.
  Inicio's date, Business and greeting remain unchanged, with no intro sentence.
- **Phone:** existing page titles remain. Activity's heading keeps 34px before
  its content. Negocio keeps 8px between its title and sentence and 34px before
  the settings content.
- **Settings intro:** 16px regular body text, 24px line height, secondary ink
  `#56635e` (white at 70% in dark). It wraps without truncating or shrinking. Its
  briefcase icon stays at 1em (16px), centered on the first line and never shrinks.
- `PageHeading.tsx` owns titles and the sole intro key,
  `business.page_intro.business`; `BusinessHeader.tsx` renders them in the top bar.

### Top bar, canvas and search, approved October 28, 2026

- **One bounded box.** Every Business screen's content and its top bar share one box:
  fluid up to 80rem (`BUSINESS_CANVAS_MAX`), centered beyond it, Registros included. The
  bar's controls end on the content's right edge. The bar is opaque for its own
  height, so scrolled content never shows behind the heading. Owner:
  `body[data-workspace-bounded]` in `globals.css`, set by `BusinessHeader.tsx`.
- **One bar, one order:** heading · upload island · Buscar ⌘K · Agregar · invitation, privacy,
  notifications · avatar. The title takes the 44px line of the controls, so all sit on
  one center line. Agregar appears once per screen, in the bar, never on Negocio. A
  screen's toolbar keeps only its own tools (Registros: views, period, currency, filters,
  Export, table settings).
- `ListFilterToolbar` owns the toolbar padding, chip row and gap to the table in Bandeja, Registros and Actividad.
- `EmptyState` owns the filtered and search-empty art (`/brand/records-search.webp`) in all three lists.
- **Search field:** "Buscar ⌘K", 200px, a field and never a hover expansion. When
  the bar has no room beside the heading and Agregar it becomes the 44px search
  button. A phone keeps its own search icon.
- **Scoped search (Bandeja, Registros):** the list owns its query (Registros' report
  request and URL, Bandeja's return position) and lends it while on screen
  (`foundation/list-search.ts`). The bar's button reads "En Bandeja · Buscar", or the
  applied filter, "En Bandeja · colmado ×"; the × clears it. A phone keeps the
  list's own search field.
- **One search window.** Compact by default: 680px, centered on the content, laid over
  the bar. It widens to 1040px only beside a highlighted record that has a preview,
  and highlights the first such record itself. It never shows an empty preview pane,
  and it has no manual Collapse toggle. On a list it opens with the scope chip
  ("En Registros ×"): results keep that list's kinds, actions keep that list's (Agregar
  and Exportar in Registros, Agregar and the forwarding address in Bandeja), and
  screens are left out. Enter, or the first row "Filtrar Registros por “…”", filters
  the list and closes. Removing the chip, or Backspace in an empty field, searches the
  whole Business. Empty, the window lists recent searches, then actions; screens show
  only when typed text matches one. Chat search keeps its own window unchanged.
- **Setting jumps:** a setting result opens its tab in Negocio and focuses the
  row. Search offers only the settings visible with the current Business access.
- **Actividad:** live filters match the whole available history, not just the
  loaded rows. Scrolling loads the next page of up to 25 events. The paging
  button shows only to retry a failed load.
- **While typing:** the search window, Bandeja and Registros keep the last
  results on screen while a newer non-empty search loads in the same scope.

### Upload island, built November 27, 2026 (#2496)

The island is a 40px pill that says how this browser tab's uploads stand while
Agregar documentos is closed. Owner:
`web/components/business-app/ReceiptUploadIsland.tsx`, with its motion in
`receipt-upload-island.module.css`. It replaces the upload chip of the top
bar, which is deleted.

**Place.** The island sits 8px left of Buscar, on the bar's center line, and
grows to the left. It lies over the bar and takes no room in it, so the
heading, Buscar and Agregar keep their place and their width. On a phone it
sits left of the search button and shows its icon alone, at 40px.

**States.** `uploadBatchView` in `receipt-upload-view.ts` owns the state and
every count, for the island and for the panel. Uploading wins over failed, and
failed wins over saved.

| State | Icon | Words (es-419) | Colours |
| --- | --- | --- | --- |
| Uploading | A ring that fills as the files go up, with an up arrow inside | "3 de 7" (`business.intake.island_uploading`) | Neutral: `#172b26` on white with a `#C9CFC9` border. Dark: white on `#1f2225` with a border of white at 18% |
| Saved | A check that draws itself | "7 subidos" (`business.intake.chip_saved_other`) | Neutral |
| Failed | An alert circle | "1 sin subir" (`business.intake.summary_failed_one`) | `#9e2f39` on `#f6dfe0`. Dark: `#ec9aa0` on `#4a2a2f` |

- The words are 14px, medium, with tabular digits. The ring and the check are
  `#2f5a49`, and `#8fcbb0` in dark.
- Up to four files go up at once (`UPLOAD_LANES` in `receipt-upload-queue.ts`).
  The first number is the first file not yet finished, so it never runs ahead
  of what is done. The ring adds the sent part of every file in flight.
- The total counts each file once, also after a retry. The saved count is
  documents, so the same bytes under two file names count once. The failed
  count is the files that failed plus the files the queue refused.
- While files upload, the button's accessible name is "Subiendo 3 de 7"
  (`business.intake.chip_uploading`). In the other states it is the visible
  words. A status region speaks only when the state changes: uploading, saved
  or failed. It does not speak for each file.

**When it shows.**

- It shows only the uploads entered in the selected Business.
- It hides while Agregar documentos is open, and when nothing uploads, failed
  or was just saved.
- Saved shows for 2 seconds after the last file saved, then the island closes.
- Failed stays until each failed file is retried or removed.

**Click.** A click opens Agregar documentos on that batch, and the island
grows into the panel. Opened this way, the panel puts focus on the first
failed or refused file's button, when there is one. Closing the panel shrinks it back into the
island. `clearSettled` in `receipt-upload-queue.ts` then forgets the saved
files and keeps the files that wait, upload, failed or were refused. The
island never opens a record. The panel's button "Revisar 7 documentos"
(`business.intake.review_count_other`) opens the saved batch in the dossier.

**Motion.**

- Out: a 40px dot slides out from under Buscar, then widens to its words. The
  whole entrance takes 600ms.
- Between states only the width and the icon change.
- Close: the words fold back to the dot, then the dot slides back under Buscar.
- The grow into the panel and the shrink back take 380ms.
- The entrance and the grow run longer than the 250ms of [Motion](#motion).
- With reduced motion the island appears and disappears. Nothing slides,
  grows, bobs or draws.

**With a record open.** `BusinessPanel` reports the record drawer and its
size to the island.

- Beside the narrow drawer (640px, at most half the screen), the island slides
  left only as far as it must to stay 12px clear of the drawer's left edge.
- Behind the wide drawer (1040px, at most 80% of the screen), the island is
  hidden. It comes back in its current state when the drawer narrows or closes.

**Leaving the tab.** The browser asks first while any file waits, uploads or
has failed.

### Sidebar and account

Lucas set this on October 20, 2026. The left sidebar is where you work; the
top right is who you are.

- **Top left:** a neutral briefcase icon and the selected business display name
  entered during setup. Do not show an initial badge or a role subtitle. Use the
  same business name in the menu header; it is separate from the legal name.
  Its menu switches business and opens **Configurar negocio**. The open and close
  toggle sits beside it. The collapsed rail keeps the same briefcase icon.
- The Business menu starts with a briefcase avatar placeholder and the saved
  business name. The signed-in member email and “Your access” role form an identity
  block directly underneath. A divider separates identity from the Invite
  collaborator and Configure menu rows. A second divider separates Add business
  and Switch business. Use the same plain row pattern for all actions. The email
  is account identity, never the receiving address. Add business stays disabled
  until its supported action is connected.
- Invite opens a centered short-task dialog on desktop and the existing full tray
  below the desktop breakpoint. Home keeps its position and width behind it.
  The access picker floats beyond the dialog on desktop; on small viewports it
  uses a nested fit tray and returns focus to the selector. Recipient rows wrap
  access beneath email on narrow screens. Keep body type at 16px and helpers at
  14px; scroll a long batch within the dialog or tray instead of shrinking text.
- Choose the container by purpose:

  | Container | Purpose |
  | --- | --- |
  | Business menu or submenu | Quick choices near the trigger, such as switching business or choosing an action. |
  | Centered dialog, tray on small screens | One short task, such as preparing and sending invitations. |
  | Right dossier | Inspect or edit an item while keeping its source visible, such as a receipt beside its list. |
  | Business settings | Ongoing management of collaborators, access and invoicing configuration. |

- **Then:** the screens: Inicio, Bandeja, Registros. Negocio is reached from the
  business menu (Configurar negocio), the one door.
- **Foot of the rail:** the Cuadrao mark, small and quiet.
- **Docked sidebar, locked October 23, 2026:** Business desktop has two modes,
  Expanded at 240px and Icons only at 64px. The sidebar sits beside the shared
  canvas and never covers its content. Only an explicit toggle, keyboard
  shortcut or preference selection changes its width. The canvas resizes with
  it during the existing 200ms transition. Hover, focus, Escape and a click in
  the page do not change the mode.
- **Saved mode:** a new Business workspace starts Expanded. The saved Business
  choice wins after that. The toggle and preferences update the same choice.
  An old Business On hover preference becomes Icons only. Personal preferences
  remain separate. At tablet widths the rail stays Icons only; phones keep the
  existing navigation. These responsive changes do not overwrite the saved
  desktop choice.
- **Collapsed labels:** hovering or keyboard focus shows the existing simple
  tooltip after 300ms. It names the destination and its shortcut when present.
  It never opens a flyout or expands the rail. Clicking an icon navigates
  directly. The active destination stays highlighted and each icon keeps an
  accessible name. Escape dismisses the tooltip. Reduced motion removes the
  width animation; the choice and navigation remain available.
- **Opening and closing the rail** takes 200ms, ease out. Nothing inside
  changes shape: icons keep one position, labels fade, the business mark
  stays where it is, and the open header stays until the rail has closed.
- **Screen icons** are Phosphor: outline when idle, filled on the screen you
  are on. Becoming the current screen crossfades the two weights in 120ms (the
  outline leaves 60ms later, so the icon never dims) and settles the icon from
  92% to full size in 180ms, ease out, no overshoot; a press shrinks it to 92%.
  Each icon also acts out its screen in one short move: Inicio's house
  (Phosphor `house`, Lucas, October 27, 2026) hops and lands, settling on its
  ground (420ms); a receipt drops
  into the Bandeja, bounces once as the tray dips 1px, then slides in behind
  the lip (560ms); Registros' table (Phosphor `table`) unfolds from its header
  row and settles (400ms); Facturación's receipt (Phosphor `receipt`) lifts
  like a sheet picked up (240ms); Actividad's clock hands turn back one full turn
  while its rewind arrow pulls back and settles (520ms), both about the clock's
  center. The move plays on pointer hover over the
  row's soft fill (no move replays on leave), on keyboard
  focus, and when the icon becomes the current screen, which is the only
  trigger on phones. A move under way finishes rather than restarting, and
  every move ends at rest. At rest the icons are Phosphor's, pixel for pixel.
  Nothing plays on first paint or while the rail opens or closes. Reduced
  motion swaps the weight at once and moves nothing. The rail and the phone tabs share one owner:
  `components/business-app/nav-glyphs.tsx` and its stylesheet. Which screens exist, their order and their
  number key live in `components/business-app/business-screens.ts`, for the rail, the phone tabs and the
  shortcuts. Phone tabs: Inicio, Bandeja, Registros, and Facturación while the server offers it, in even widths.
- **Top bar:** spans the one canvas. From the tablet stop up, Inicio shows the
  current localized date in small muted uppercase above the welcome greeting on
  the left, using the existing display font. Its search field sits near the right,
  followed by the invitation hand-heart, **Ocultar montos**, notifications and the account. Other desktop
  screens omit the greeting and search field; Cmd K still opens search. Business
  search opens below the field with aligned right edges, and expands left from
  that fixed edge within the viewport. Without the field, it uses the same header
  region as its anchor. Personal search and phone search keep their own layouts.
  **Agregar** belongs beside each content heading on desktop. On Inicio it sits
  in the top bar; with bank matching on, Registros keeps Igualar sugerencias beside it.
  Phones keep Agregar at the top of each screen instead. Its dropdown segment
  exists only when it has an available secondary action. Copiar dirección de
  reenvío requires the owner's address and the server-owned
  `receivingChannels.email.available`, read through `useForwardAddress`. The
  Business's RNC or cédula row requires `tax_id` on the chosen Business in
  `GET /business/spaces` and the same add permission as the address row. It
  shows the copy icon first, then the number formatted by its type
  (1-32-76419-6 or 402-3817265-0). A click copies the digits only, turns the
  icon into a check for `COPIED_HOLD_MS` and keeps the menu open, with no toast.
  Its accessible name is «Copiar, número», and «Copiado» is announced. A
  refused copy opens Negocio › Datos. With no
  secondary action, Agregar is one rounded pill with no chevron or focus stop.
  Its width shrinks naturally; height, padding, alignment, order and gaps stay.
  Agregar offers no export item. Registros keeps Exportar registros in its
  toolbar, including phones. Existing export contracts remain in
  [API_CONTRACT.md](../../../docs/API_CONTRACT.md) and
  [openapi.yaml](../../../docs/api/openapi.yaml).
  Home greets by the viewer's local time on desktop and phone: 05:00–11:59
  Buenos días / Good morning; 12:00–17:59 Buenas tardes / Good afternoon;
  18:00–22:59 Buenas noches / Good evening; 23:00–04:59 Noche de enfoque /
  Late-night session. Add a comma and the saved preferred name only when present.
  Reuse the sign-in typewriter on the first visible Home appearance in a browser
  tab's session. Reserve the whole phrase's layout and expose it once to assistive
  technology. Reduced motion is static. Navigation, reload, viewport, language,
  name and time-period changes do not replay it. Store only a session sentinel,
  never the greeting or name. Local date and period refresh at boundaries and
  when the page resumes; server rendering does not guess the viewer's clock.
  Content scrolls under the bar through a soft fade in the surface's own
  color, on every screen the bar is on. A screen starts 32px below the bar
  (16px on a phone), and Inicio's cards sit 24px apart from the tablet up.
- **Top right of the canvas:** the person's account (Perfil, Ajustes, Ayuda
  y legal, Comentarios, Cerrar sesión). Ajustes and Comentarios open centered;
  see [Ajustes](#ajustes-approved-november-2-2026). Phones already put the
  account there.
- **Negocio** is a page, not a sheet: Perfil, Recepción, Acceso and
  Propiedad. See [Negocio](#negocio). Nothing about the business lives in the
  account menu.

### Buttons

Four levels, never a fifth (Lucas, October 21, 2026). All are fully round with
a 44px target.

| Level | Look | Use |
| --- | --- | --- |
| **Primary** | Cuadrao green fill | The screen's one main action: Agregar, Aprobar, Descargar. One per screen or sheet. |
| **Secondary** | Outlined | An alternative next to the primary: Volver, Revisar después, No es este. |
| **Quiet** | Green text, no fill | An action inside content: Reintentar, Ver correo, Mostrar más. |
| **Danger** | `#9e2f39` | Only the confirm of a delete, inside its alert. The outlined form opens that alert. |

- Black fills, ad-hoc green pills and one-off outlines are not a level. Pick
  the nearest of the four.
- A sheet's X is its only way to leave. Do not add Listo or Hecho to a sheet
  just to close it. A footer button names the next step (Guardar, Aprobar).
- Agregar stays green beside the content heading on desktop (Lucas, October 25,
  2026). With bank matching on, Registros also keeps its Igualar sugerencias
  action beside it. This placement replaces the earlier global top-bar action rule.
- `components/business-app/business-ui.tsx` owns the classes
  (`primaryButtonClass`, `secondaryButtonClass`, `quietButtonClass`,
  `dangerButtonClass`, `dangerConfirmButtonClass`). Compose a width or a margin
  onto one; never copy its colours.
- Setup previews inherit these exports and the app stylesheet. Do not maintain a
  second button palette in the sketch. Cancel, Skip for now and Save and close
  use Secondary when paired with the primary form action. Change path beside
  Continue setup is also a Secondary alternative, not a green Quiet action.
- Copy controls use `foundation/CopyButton.tsx`. Copy the raw value; keep the label
  stable while the icon becomes a check for two seconds. Announce success to screen
  readers. Do not add a persistent Copied sentence or a second success notification.
  A failed copy leaves the value selectable and shows a short inline repair message.
- Tabs, the segmented control, icon-only round buttons, rows and menu items are
  their own components, not button levels.

### Segmented control

One control picks one of a few periods or views. A tinted track holds the
segments; the chosen one is a filled pill with a border. It is a radio group:
arrow keys move the choice. Keep it to four short words or fewer. A rare choice
(any other dates) is a link under the control, not another segment.

States (Lucas, October 27, 2026). One set of tokens, `--segment-*` in
`web/app/globals.css`, serves every selector and set of page tabs; no screen
patches its colours.

| State | Light | Dark |
| --- | --- | --- |
| Track | `#EDECE6` | white at 6% |
| Selected | white fill, `#7d8a84` 1px border, `#172b26` label | white at 16% fill, white at 60% border, white label |
| Default label | `#56635e` | white at 70% |
| Hover (unselected) | black at 5% tint, `#172b26` label, no border | white at 6% tint, white label, no border |
| Focus | 2px inset ring in Cuadrao green | 2px inset ring in Cuadrao green (`#8fcbb0`) |
| Disabled | 50% opacity, no hover | same |

The selected pill's border keeps at least 3:1 against the track and the fill
(light 3.04 and 3.6, dark 6.55 and 3.91). Every label and count keeps 4.5:1 or
more. A hovered segment never shows a border, so it never reads as chosen. The
geometry and spacing are unchanged.

Its thumb moves on springs, not a fade or a jump:

- The edge that leads the move is quick; the trailing edge follows on a softer
  spring. The thumb stretches by changing its width, never by scaling, so its
  round ends keep their shape. It lands with a small bounce.
- Pressing a segment reaches the thumb about 14px toward it. Releasing
  commits the move. Sliding off with the button down springs it back.
- With reduced motion on, the thumb moves straight to its place.

### Notifications

Severity picks the surface, never habit (Lucas, October 20, 2026). The same
news at four volumes:

| Surface | When | How it leaves |
| --- | --- | --- |
| **Toast** | A finished save, copy or download. | On its own after 4 seconds; 8 with an action. |
| **Error toast** | The failed action’s place is gone (see Errors). | After 8 seconds, with Reintentar. |
| **Banner** | A condition of the whole app: the service is degraded, access changed, offline. | Docked at the top of the app, never inserted mid-page. Stays until the owner closes it or the condition ends. |
| **Alert** | A choice that must come before anything else: delete, close a month, remove access. | Only by choosing. Never two at once. |
| **Badge** | Something waiting quietly: receipts to review, new since the last visit. | When it is cleared. |

Toasts form a deck of up to three. Repeated deletions of the same kind and repeated restorations replace their own card; Deshacer affects only the latest action. Consecutive Registros matches still share one toast and one
Deshacer for their run. A choice alert never stacks.

### Business notification list, local design preview

The bell opens a compact, flat 400px popover with a 16px radius and a hairline
border on desktop. Width and height stay inside the viewport; only the list
scrolls. Phones use the shared bottom sheet. The header uses a quiet double-check
control to mark all read, with a full accessible label, and a close control.

Rows show a small unread dot, a bold unread title, a muted timestamp, and quiet
action and dismiss controls with 44px targets. Product updates have a subtle
neutral tint. All/Unread is a compact inline menu with arrow-key navigation;
Escape closes that menu first and returns focus to its trigger. Dismissing a row
returns focus to the filter. The list never repeats task or inbox counts.

This local design uses three sample notices only in development with mock auth
and the preview prop. Read and dismiss state belongs to the selected Business
and lasts only while this shell is mounted. Direct and nonmock use is empty.

Notification empty states share a static 88px bell illustration in the auth
envelope's rounded forest-green, cream, sage, and lime style. Use transparent
artwork with a subtle theme-aware backdrop. Keep the panel title left-aligned
and center the illustration, 16px state heading, and 14px explanatory copy.
No notifications hides the filter and mark-all control and has no CTA. Nothing
unread keeps the filter and offers a quiet View all action that restores the read
list. These states derive from the available notice lists. Loading and failures
must remain distinct when the backend is connected. Final dismissal moves focus
to the empty heading; View all returns focus to the filter. Phones keep the shared
content-sized bottom sheet.

### Live bell (#2913)

The bell is the person's, not the Business's. It lists the notices the server
holds for that person from any Business, and it stays the same when the person
switches Business. The server owns the list, its order and what was read.

The dot means unseen notices. It shows while any notice is unread. A WhatsApp
file that is still being read raises no dot. The dot pops once when a notice
arrives. A dot that comes back with no new notice stays still. There is no
sound and no other animation.

The bell learns about a change by push, and never asks on a timer (Lucas,
December 15, 2026). The server sends an empty message on the person's own
private channel, and the bell then reads its list. The message carries no
notice. The bell reads on these events and on nothing else:

- The page loads.
- The channel joins or rejoins.
- The message arrives.
- The person returns to the tab or to the window, or the browser comes back
  online.
- The person opens the bell.
- The person assigns a file in Ajustes › WhatsApp.

A hidden tab leaves the channel and asks nothing. When push is not available,
the bell still reads on every event in the list, and it shows no state of its
own for that.

A read that fails keeps the last list and the dot, and the next event reads
again. Only a first read that fails shows the failure line with Reintentar,
because there is no list to keep.

An invitation expires by the clock with no timer. Its row can stay until the
next read, and the server refuses to accept it. For a person with no Business
the bell opens by itself when a notice waits.

The same message refreshes Archivos sin negocio in Ajustes › WhatsApp and its
count. Only held files appear there or count. A pending read, including a
next-day retry, does neither. The list has no polling timer. With the bell's
switch off there is no bell and no channel.

### Personal invitation to Cuadrao

The account menu opens Invitar a Cuadrao with a hand-heart icon. This invitation
introduces Cuadrao to someone who keeps the books for one or more businesses and
grants no Business access. The window's line reads «Comparte Cuadrao con alguien
que lleve las cuentas de uno o varios negocios.»
Desktop also shows the same hand-heart before the privacy eye, with a 44px target
and shared tooltip. Both entry points open the same dialog and invitation history.
Closing returns focus to the opener. Phones retain only the account-menu entry.
Rewards remain outside this checkpoint.

Use a centered, flat desktop dialog and the shared phone sheet. Center the
hand-heart, title, and short explanation. Link and Copy share a row; email and
Send share the next row. Stack these controls on phones. Reuse FormField validation,
44px actions, CopyButton feedback, theme colors, and close/focus behavior.

A quiet divider introduces sent and joined counts. Invitation history opens
inside the same surface with Back, keeping the email draft. Show newest invitations
first with email, date, and quiet status. Copying a link does not raise sent counts.

The existing account answer supplies one availability flag to both entry points.
The feature is absent when its server switch is off or public signup is open.
Opening the window reads one server answer; the link is made on first open and
stays stable. Loading keeps the layout and disables Copy and Send; a failed
load offers Retry. Counts and newest-first history (20 per page) come from the
server. Sending keeps the email draft on refusal and updates the counts on the
server's accepted answer. Sample mode uses the same window with sample answers.

After a DGII file (606 or 607) that left no record out, the export's result
notice may turn into one question in the same box (#3120): «¿Conoces a alguien
que todavía hace el 606 a mano?», with the number of the form just exported, the
hand-heart, and the outlined Invitar a Cuadrao button, which opens this same
window. The server decides inside the export's answer: from the person's second
month of such exports, three times ever, at least three months apart, never
again after its X or after the person sent an invitation, and never while
invitations are off. The web draws that answer and reports the showing and the X.
The box keeps its bottom edge and width and grows upward in 260ms while the old
words fade where they stood over 120ms and the question fades in over 190ms,
starting at 70ms. Reduced motion only fades. The question stays 12 seconds with
the deck's pauses and no ring, never takes focus, and leaves like any toast. A
press elsewhere on the page, a change of screen or Business, a new notice or a
new export takes it away at once, and any of those while the notice still shows
means no question that time. So does closing the notice, using Descargar de
nuevo, another notice on screen, an open dialog, sheet or menu, or a file that
arrives after the person left Registros. After the
window closes, focus returns to where it was before the question. Phones show
the same box above the tab bar.

The personal link and invitation email open the existing access-request card.
There is no automatic admission, Business access, reward, revoke or expiry.
A new request can credit one invitation; approval and confirmed account creation
determine joined status, never the browser.

### Floating layers

An anchored overlay opens in the top layer, above content and the toast deck.
It flips when it would run out of room and stays inside the viewport, without
moving the anchor's content. The dossier's problem jump washes the target for
2.4 seconds without changing its stacking order; the wash clears at the end.

### Toasts and saves

- One presenter, bottom center. Desktop: 360px wide, 24px above the bottom.
  With the dossier open, center in the list area between the sidebar and the
  dossier if it fits the deck and 24px on each side.
  Otherwise center over the dossier, 16px above its action bar. Phone: 16px
  on either side and 16px above the 64px tab bar and bottom safe area.
  The solid surface uses the shared corners and state colours; no side stripe.
  Open menus, popovers, pick lists, sheets and dialogs paint and receive
  clicks above the toast. A result stays after the overlay closes.
- Newest in front, with older cards peeking 10px behind and 5% smaller per step.
  Pointer hover or keyboard focus opens the deck, with 8px between cards.
  A fourth pushes the oldest and its action out. For toasts with no action,
  matching kind and words restart the existing clock. Action toasts stay
  independent even when their words match. An explicit batch replacement
  moves the same card to the front, with a fresh clock and no enter motion.
- A toast lasts 4 seconds, or 8 with an action. Every timer pauses on hover,
  focus inside the deck or a hidden tab. The action’s 2px ring shows the
  remaining time in the state colour.
- Swipe down or sideways past 45px, or with a quick flick, to dismiss; an
  upward swipe resists. The 28px X has a 44px target. Cmd+Z or Ctrl+Z runs
  the frontmost Deshacer, except in an editor.
- A notice may carry one question that it turns into when its own clock runs
  out, it is alone in the deck and no dialog, sheet or menu is open. It keeps
  its box, gets a fresh 12 seconds with the same pauses and no ring, and shows
  one outlined button before the X. A notice that is closed, swiped away or
  used never turns. See Personal invitation to Cuadrao.
- Clearing a scope removes its action toasts. Toasts with no action keep
  their remaining time. Every action has a scope. A Personal, Venta or supporting-file result belongs to the document revision it left, not the Más menu.
- Never insert a banner mid-page that shifts the content. Field errors stay beside their field.
- A failed save never shows as success. Keep the owner's input and offer one
  honest retry.
- A failed collection or payment mark restores the item and keeps its error
  beside that row inside Por cobrar or Por pagar. A failed Undo whose row is
  absent stays inside the same card. Neither shifts the card headers.
- Retry keeps the restored row and error visible, disables duplicate attempts,
  and shows saving progress. Clear only that item's error after its save
  succeeds. A different item's save never clears it. Keep the error announcement
  separate from the changing retry control so progress does not repeat it.
- Info and success are polite (`role="status"`); an error is `role="alert"`.
  Toasts do not take focus, and their actions are reachable by keyboard.
  The compiler still refuses a warning toast.

### Errors

Type the error first; each type has its own surface (Lucas, October 20, 2026):

| Type | Example | Surface |
| --- | --- | --- |
| Validation | A typo in an RNC | Inline under the field, after the owner leaves it and live from then on. The action stays pressable and a failed press lists each broken field (see Forms). |
| Refused value with a named reason | "Servicios + Bienes supera el subtotal" | Show only the reason under the open field. Use the same words from the server registry as the Registros tooltip. Keep the value and Cancelar. Omit the support line, Ref. and Reintentar. |
| Refused value without a named reason | "No se guardó {{field}}. Revisa el valor." | Keep the field open with Cancelar and Ref. Omit the support line and Reintentar. |
| Network | The connection dropped | The banner docked at the top ("Estás sin conexión. Lo que hagas ahora no se guarda hasta que vuelva."). It moves the bar and the page down, never covers them, and leaves when the connection is back. |
| Unconfirmed save | The connection dropped during a save or the server returned a 5xx | Say inline that the save is unconfirmed. Show Ref. and Reintentar. A failed confirm says so inside its alert, whose button tries again. |
| Failed action with no place left on screen | Sign-out or undo failed | One error toast with Reintentar. If the action's original place still shows, failure stays there instead. |
| Refused for good | `business_unavailable` (403 or 404) or `email_capture_unavailable` (503) | Only `refusedForGood` in `failure-screen.ts` decides this case. Show the reason, "Si crees que es un error, escríbenos a hola@cuadrao.ai." and Ref. Omit Reintentar. Other 503 responses, including `business_bank_unavailable`, keep Reintentar. |
| Permission | Access was removed, or the signed-in Business home is unavailable | A full-page notice with the way back. The access-unavailable notice groups the lockup, page heading, support link and sign-out action in one centered, wrapping column, with the foundation type and spacing scale. `BusinessClosedNotice` owns this composition; the home must not grow a separate logo area above it. Its action reads `primaryButtonClass` from `business-ui.tsx`, and the support link uses the shared focus outline. `auth.business_unavailable` owns the selected-locale copy; `support-email.ts` supplies the address. Access decisions and sign-out behavior are unchanged. Session and identity recovery also replace the page under the contract below. |

- When the surface that failed has closed, send the owner to where the work
  lives. A copy of the forwarding address that fails from the Agregar menu or
  from search opens Negocio, Recepción, where the address shows with
  its own copy button.
- Every error has a way out. Correct the value, use Cancelar, Reintentar or Actualizar, or follow "Escríbenos a
  hola@cuadrao.ai". A dead end is never shipped.
- Never "Ocurrió un error". Say what broke and what happens next.
- A modal is the last resort, for a choice the owner must make before anything else.

### Session recovery, approved November 7, 2026

The missing-session screen uses the approved full-page composition: the complete
Cuadrao lockup at the top left, the sculpted green doorway above a centered
heading, one explanation, and one wide pill action. The canvas is cream in light
mode and uses the existing dark palette in dark mode. The shared
`BrandedStatusScreen` owns this presentation. It contains no private workspace,
account name, avatar, sidebar, close button, support address, or invented reference.
The locale catalogs own the Spanish and English strings from #1846.

- A successful check with no session shows the missing-session screen. Its
  **Iniciar sesión** action opens login. It does not claim expiry, inactivity,
  an account change, or lost text.
- A failed session check shows **No pudimos comprobar tu sesión**. **Reintentar**
  checks identity again. During that check the action is busy and disabled.
  A wake or focus error uses this state, never the account-change notice.
- Only a verified different user shows **Cambió la cuenta activa**. **Ir a Inicio**
  uses a clean Business route after fresh identity and access checks. Old account
  data and pending mutations never follow the new user.
- Initial identity checks keep the existing delayed startup loader. Starting a
  background check for the same account leaves the workspace and focus intact.
  Intentional logout keeps its normal flow.
- Each settled recovery state focuses its heading once and uses a public document
  title. Retrying the same state does not refocus it. Progress is announced politely.
  Both themes preserve contrast, keyboard focus, narrow reflow, and reduced motion.

### Success

1. **Say what happened, with the specifics.** "Gasto de RD$3,450.00 en
   Ferretería La Esquina aprobado", not "Listo".
2. **Offer the next action.** Approving offers the next receipt. Exporting
   names the file. A check mark with no button is a dead end.
3. **Dismissal follows stakes.** A saved setting gets a toast. A closed month
   gets a summary that stays, with what to file next.
4. **Leave one open loop.** Closing a month points to the 606 and 607; an
   invite points to its status.
5. **Celebration scales with rarity.** Only the first closed month gets a
   moment. Every other save is quiet.

### Avatars

`Avatar` owns every picture of a person.

- The person's photo when there is one; else two initials (first and last
  word, or the first two letters of one word, or the name before an email's
  @); else a person icon.
- The tint comes from the name, so a person keeps one color everywhere. Every
  tint keeps its initials at 4.5:1.
- Sizes are 24, 32 and 40. People are round; the business is a square mark.
- A pending invite draws a dashed ring instead of a fill.
- A group overlaps up to three and counts the rest as "+N".

### Toggles

`Switch` owns every on/off control.

- The rail is twice the knob's diameter plus its padding, so the knob travels
  one diameter. The rail's corner is the knob's radius plus the padding, so
  the curves stay concentric.
- A press widens the knob toward where it is going; the release carries it
  there on the same springs as the segmented thumb.
- One flip changes four things together in 250ms, ease out: rail colour, knob
  position, knob shadow and the label.
- Space toggles it, focus shows the ring, and `role="switch"` with
  `aria-checked` announces the new state.
- Optimistic: it flips first, shows a spinner in the knob while the server
  answers, and rolls back if the server says no, saying so beside the switch
  with Reintentar. Never a toast.

### Empty, zero and loading

These three states look different:

- **Empty:** nothing is recorded yet. Show what is missing and one action to add it.
- **Zero:** the records are complete and the real total is RD$0.00.
- **Loading:** a request is running. Show loading only while something is truly
  pending, never on a settled empty state.

A month with no receipts is not a closed month at RD$0.00. Unknown is never shown as zero.

### Loading views

This rule holds for every surface. A surface's loading view is that surface
rendered with its data still pending: the same components in the same positions,
so nothing moves when data arrives.

- The loading view never invents what the server owns: column names, labels, and
  whether a card or a guide shows. Those stay placeholder bars until the server answers.
- Visibility the server owns comes with the first page's data, as `/me` carries guide
  dismissals. A block that will show holds its place while pending; a block that will
  not show never takes one.
- Each main block carries `data-surface-block` on the component both views share.
  `web/__tests__/surface-loading-parity.dom.test.tsx` fails when a covered surface's
  loading view has a missing, extra or reordered block.
- A surface shown again draws what it last showed, with no loading view, while it
  is read again. The [web data cache](../../../docs/ARCHITECTURE.md#web-data-cache) owns this.

### Entry into Home

Keep the sign-in button busy while checking credentials. During Business startup,
use one Cuadrao loader across session, directory, consent and profile checks.
Show it only after 300ms of continuous pending work. A faster entry goes straight
to Home. Keep the same loader mounted between checks; do not insert a full-page
skeleton or restart the bar. Never delay ready content to finish an animation.

The loader uses the destination canvas in each theme. Its bar is indeterminate
unless progress is measured. Reduced motion shows a static indicator. Announce
loading once per episode with a polite status; do not move or trap keyboard focus.
Consent prompts and actionable errors replace loading as soon as they are known.
Once Home can render its structure, it follows [Loading views](#loading-views).
Unknown values remain distinct from zero.

### Growing lists

Rules for any list that grows past one screen, Bandeja first:

- **Ver más** and **Ver menos** show and hide rows already loaded.
- **Cargar más** fetches the next batch. These two are different actions; never
  swap their labels.
- If a fetch fails, rows already shown stay, the scroll position stays, and a
  **Reintentar** button appears.
- Row height stays stable as rows load. Focus stays where it was.
- Hide the control when there are no more rows.

### Dense tables

Lucas set these on October 21, 2026, for working surfaces such as
Registros. They win over the 16px body and the golden spacing inside the
table only.

- Text sits left, numbers right, in tabular figures. Nothing is centred.
- No stripes. One hairline between rows. Hover lights the row's surface in
  80ms; every transition stays under 150ms, with no bounce.
- The header pins on vertical scroll. The first column pins on horizontal
  scroll, and a column that is the point of the screen may pin right.
- An empty cell is "-" when missing (read as "Sin dato", or as what it means,
  such as "Sin recibo" in Comprobante), a real 0.00 only when zero is known,
  and a skeleton only while loading. A blank cell is a question, so no cell is
  left empty.
- Long text truncates to one line with a tooltip. Numbers never truncate.
- Row actions appear on hover and on keyboard focus, each with its key, over
  text columns and never over a number. Touch gets a kebab. Every action is
  also in the tray and the keyboard.
- A sort arrow shows only on the sorted column.
- Density: Compacto 40px, Normal 48px (the default), Amplio 56px. Type stays
  14px in every mode; inputs stay 16px. The choice sits in a quiet view
  options button and is kept per person on the account (`table_density` on
  `/me`; owner `table-density.ts`). Registros keeps its row height in its
  table layout instead, as [Registros](#registros) says. Phones ignore it:
  rows become two-line list items of at least 64px.
- Single-letter keys work only while focus is in the table and not in a field.

## 4. Accessibility

- Every control shows a visible focus ring, `0 0 0 0.125rem`.
- Icon-only buttons have a Spanish label.
- Every target is at least 44px.
- Meaning is never shown by colour alone.
- Reduced motion is respected, as in [Motion](#motion).

## 5. Dominican formats and language

- The app is Spanish first (`es-419`) by default. A person may choose English in
  Preferencias > Idioma de la app, saved on the account. `resolveLanguage` is the
  one owner: the account, then the device, then `es-419`. The browser is ignored.
- A typed date reads DD/MM/AAAA. A shown date follows [Numbers](#numbers).
- Every amount shows its currency, once per list as [Numbers](#numbers) says,
  with two decimals. Number separators follow the `es-419` locale.
- Never convert currency. An amount in another currency keeps its own currency label.

## 6. Core screens

Each screen uses the foundations and components above. Product's per-screen
rules go in each screen's slot and win over the general rules in this guide for
that screen.

### Sign-in

Founder direction: keep the current sign-in form and add an image panel beside it
at wide widths. This is not a full redesign. Product owns when it ships.

Photo brief for the side panel: real Dominican business counters, hands and
documents in daylight. No stock imagery or clichés. Nothing private appears in
frame, such as readable names, tax numbers or amounts.

**Behavior rules (pending from Product).**

### Inicio

Inicio redesign, approved by Lucas on November 9, 2026. The header stays: date, greeting and Business name, with no "Resumen del negocio" heading.

The month is a control in the month card's header band, "‹ Mes Año ›" at the card-title size. On desktop the greeting lives only in the top bar; a phone shows it above the cards. The picker shows only the current month and supported past months, bounded by the service-provided current and earliest month. Future months are omitted, not shown disabled. When no earlier supported month is known, show the current month alone. Keep the month control visible even with one option so later bulk-upload history uses the same control.

Pendientes comes first, then the month card. While settlement is on, Cobros y pagos (Por cobrar and Por pagar) follows below the two cards; those cover every month, so they sit apart from the month card.

Two columns once the canvas is 56rem or wider: Pendientes on the left, flexible, and the month card on the right at a fixed 440px, 24px apart. Both cards have a 57px header band in the same tint over one divider, so their tops and dividers line up; their bottoms keep their natural heights. Narrower, one column in the order above.

Pendientes shows the server's count of waiting rows and up to six rows from Bandeja. Rows with a failed read or a problem come first. Each row opens its record and shows its channel icon, name, Bandeja label and arrival time. A person who can prepare sees Resolver on a problem or Revisar on a ready row. Ver todo opens Bandeja. The month card shows Ingresos and Gastos, then Resultado neto (the largest figure, right-aligned), then ITBIS en ventas and ITBIS en compras, and a footer: "Documentos incluidos: n de total", "n en la Bandeja · Revisar" and "Faltan datos en n registros · Ver", which names compras or ventas when both tabs hold documents. Each label has a dotted-underline definition on hover and focus. The currency pill shows the ISO code whenever the Business holds documents in more than one currency in some month; its list holds this month's currencies, and the choice holds per Business for the session. There is no month close on Inicio.

- A card is a small muted label, the total at 22px with its currency, and, when anything is overdue, a red line: "2 vencidas · RD$ 12,300.00", summed exactly per currency.
- A row is a round 44px check, the name, a lateness chip ("30 días tarde" in red, "vence hoy", "vence en 8 días"; owner `formatLateness`), and the amount. A row with no due day shows its issue day instead.
- Overdue rows come first, oldest first, then the nearest due. Four rows show, then "Ver las N".
- The check removes the row and offers Deshacer, which sets it back to pendiente. A failed mark puts the row back and says so within the affected row, with Reintentar when trying again can help. The toast only confirms the mark on this screen.
- A Por pagar row opens its expense. A Por cobrar row is plain until an invoice has a record screen.

- Keep the received-document outcome separate from opening an intake action.
  Preview completion reads received receipt rows, not button clicks.
- Review-ready, still-reading and attention counts are separate groups. Give each
  its own label. Waiting uses amber; attention uses red. Never present their sum
  as the review-ready count or imply the groups are its breakdown.
- Floating preview diagnostics are opt-in through `?devtools=1`. They must not
  cover Home actions in the normal review URL.
- The phone Add action stays below the header fade.
  At rest, the fade must not tint or blur the action.
- Both money cards keep the same label and total header in populated and empty
  states. A confirmed empty list with a known Business currency shows a formatted
  zero, such as RD$ 0.00. Keep server totals when supplied; never guess a currency
  or turn an unknown amount into zero. A shared subtle divider separates the
  total header from the body in both cards. Do not add separators between their
  document rows; keep those rows grouped with spacing. Center the settled status, explanation
  and action together within the available body area.
- Either settled money card uses the shared compact empty state: a small check,
  status, one explanation and a secondary Add action into the existing document
  flow. Keep its outer card aligned with the row and its content grouped,
  without a large illustration. When both balances are settled, keep the shared passive summary.
  First-run empty states retain their useful next action.
- Inicio's two cards use one type set, a step above the dense screens: labels and
  row titles 16px, tags 13px, times and secondary lines 14px, figures 22px, ITBIS
  figures 19px, Resultado neto 34px, footer lines 15px and the "Incluye" line 14px.
  Owner: `HOME_TYPE` in `components/business-app/inicio/HomeCard.tsx`.

**Behavior rules (pending from Product).**

### Bandeja

Bandeja is the one place receipts wait. Novedades folded into it on October 20,
2026: its rows were the same receipts, and its one extra fact (what is new)
is now an unread dot.

#### Varias compras (behind a switch, off by default)

A file with several purchases is one row until the first «Crear». The title is
the file name. It sits in «Por resolver» as «Necesita atención», with the reason
«Varias compras en un documento» in the panel. It can never be accepted.

After «Crear», the parent leaves Bandeja and every count for good. Created
documents sit together where the file was, with their own read marks and status.
«Por resolver», «Listos» and Registros use their usual rules. Search still opens
the parent's list from its file name. The parent is not an Eliminados row.

Deleting or restoring a child never changes its siblings. The parent follows
its last child into and out of the existing grace period. Only the child can be
restored. A deleted purchase is restored, not created again. Purging one
child leaves the file for every other child that still needs it.

#### Tabs

Every row sits in the tab that its server group names. The web decides no tab
of its own (`receptionMatches` in
`web/components/business-app/recepcion/reception-model.ts`).

| Tab | Rows | Count |
| --- | --- | --- |
| **Todos** | Every row except a deleted one. Bandeja opens here. | None |
| **Por resolver** | The `attention` group | One server count |
| **Listos** | The `listo` group | One server count |
| **Eliminados** | The documents the owner deleted | One server count |

- Pendientes on Inicio and the sidebar both count every waiting row
  (`pending_review_count`), including rows outside Por resolver. The
  tabs own status. Filtros has only Canal and Enviado por, and picking a tab
  adds no chip.
- A row in the `reading` group shows only on Todos, as Leyendo…, and no tab
  counts it. A read that fails follows [When a read fails](#when-a-read-fails).
- A WhatsApp file that a person assigns from «Archivos sin negocio» is on Todos
  as Leyendo… as soon as Asignar answers. It stays Leyendo… while the document
  worker places it, then it takes the status its read gives it.
- For a WhatsApp sender with one Business, a new file does not show «Leyendo…»
  in Bandeja before the read finds where it belongs.
- A deleted document leaves the other tabs and every count. The owner can
  restore one for 7 days. After 7 days the document worker purges it, and
  Borrar definitivamente purges it sooner. Owner: `PURGE_AFTER` in
  `src/argus/domain/business/contracts/deletion.py`.

#### Labels

Every row shows one label, and the server gives it. The owner is
`bandeja_label()` in `src/argus/domain/business/bandeja_group.py`. The web maps
the label to a tone in `ReceptionStatus.tsx` and decides no label of its own.

| Label (es-419) | Value | When | Light | Dark |
| --- | --- | --- | --- | --- |
| Leyendo… | `reading` | The read runs, or the read limit holds it | Neutral | Neutral |
| No se pudo leer | `cant_read` | The read failed | `#9e2f39` on `#f6dfe0` | `#ec9aa0` on `#4a2a2f` |
| Necesita atención | `needs_attention` | Any other Por resolver row | `#735c14` on `#f2e8c9` | `#f6e7c1` on `#49412a` |
| Listo para aceptar | `ready` | A Listos row, also while it is being accepted | `#2f4f73` on `#dfe8f1` | `#a3c4e6` on `#27364a` |
| Aceptado | `accepted` | The row was accepted | `#2f5a49` on `#e3ebe1` | `#8fcbb0` on `#293b32` |

- The pills are soft and fully rounded. Each pair meets 4.5:1 in light and
  dark. These pairs replace the Registros tag colors for Bandeja. Owner:
  `web/components/business-app/foundation/status-chip.module.css`.
- A read that the read limit holds is Leyendo…, never red. It reads again on
  its own the next Santo Domingo day or month.
- A row that is being accepted stays Listo para aceptar, never red.
- A clean Venta, a receipt marked Personal and a receipt in a foreign currency
  reach Listos. A credit note and a Sin comprobante row stay in Por resolver as
  Necesita atención.
- A dismissed receipt without the deleted mark is not listed. Only a legacy
  import leaves a receipt that way.

#### Columns

- Todos, Por resolver and Listos show Estado with the label only, unless the
  person hides it in the column settings.
- Eliminados has its own columns: Contenido, Estaba en, Eliminado por and
  Borrado definitivo.
- There is no Motivo column, and the list shows no reasons. The reasons live in
  the dossier.

#### Enviado por

- Enviado por names who brought the row in. It is the member who uploaded the
  file or typed the note, the address an email came from, or the person linked
  to the sending phone number. An unnamed number shows its last four digits. The server sends it as
  `sent_by` for every channel. `sentByName` in `web/lib/sent-by.ts` is the one
  place that words it.
- The Enviado por filter lists those senders, so a Business that only uploads
  can filter by who uploaded.
- With no sender, the cell reads "Sin dato" (`business.dossier.row.no_data`). A phone card
  leaves it out.
- The email allowlist keeps the word "Remitente".

#### Eliminados

- A document leaves Eliminados at its Borrado definitivo time. The daily pass erases its files and rows later.
- Ver, Restaurar and the trash action have fixed places, even when an action is unavailable.
- The toolbar shows only search and Agregar. The help line sits where the
  filters sit on the other tabs. The date, Filtros, the chips, the column
  settings and Revisar recibos are not on Eliminados.
- A filter or a date set on Todos does not narrow Eliminados. Todos keeps the
  filter and the date.
- The headings line up with the other tabs. Nothing moves when you switch tabs.
  The reading notice stays on every tab, and an empty slot keeps the toolbar
  height where the column settings were.
- Owner: `searchOnly` in
  `web/components/business-app/recepcion/ReceptionPreview.tsx`.

#### Empty tabs

- An empty tab without filters shows the tray art, a title and one line, from the
  `reception_preview` and `document_delete` locale keys. A filtered list with no
  rows uses the shared filtered state and offers to clear the filters. Owner: `empty` in
  `web/components/business-app/recepcion/ReceptionPreview.tsx`.

#### Typed notes

- Creating a new typed note is off. `CUADRAO_BUSINESS_TYPED_NOTES_ENABLED`
  turns it on and is off by default. While it is off, Agregar shows no note
  entry and the server refuses a new note.
- Existing notes still show, as rows like receipts. A note added to an open
  draft still saves.

#### Rows

- Every row has one quiet pill, **Abrir**, with the same label and width in every
  state. Abrir and the row click open the record. A receipt with no draft opens
  its original and its reason, with no form.
- Listos has checkboxes for Aceptar. Por resolver has a checkbox column for Unir
  while the server joins files. A row the server lets join has a box. Every
  other row keeps a blank slot. A box turns off only while two others are
  ticked. With two ticked, the bar offers Unir. The server decides which rows
  join: an open record with one file of its own, whatever its read left. A
  "No se pudo leer" row, a credit note, a record read from its QR and a record
  from an unverified sender have no box. While the Business's reading is off, no
  row has a box. Aprobar, Aprobar todos and the
  accountant's Revisar recibos are quiet. The confirm step keeps its emphasis.
- An email is only how a receipt arrived (Lucas, October 20, 2026). Once it
  saves a receipt, that receipt is the row. An email is a row of its own only
  while it is read (on Todos, as Leyendo…, like a receipt being read) or when
  it brought no receipt (in Por resolver and Todos, counted there, as Necesita
  atención). The row shows the sender and the subject. Why it brought no receipt
  is on the email's record. A file saved before is no new row, as
  [Duplicados](#duplicados) says. Reintentar sits on the email's record when the
  server allows a retry.
- The full email history lives in Negocio > Recepción, under the
  receiving address, as a quiet Historial with its refresh.
- What arrived since the last visit carries an unread dot on the row's left edge.
  The server's unread flag decides it.
- A row is one line. Contenido and Enviado por cut with "…", with the full text
  in a tooltip on hover and keyboard focus. Phone cards wrap instead. The cut is
  a one-line clamp, not `text-overflow`, so Safari adds no tooltip of its own.
  Owner: the clamp rule in `reception.module.css` and `useCutOff` in
  `web/components/ui/CutText.tsx`.
- An email opens like a record: beside the list on a desktop, a full page
  with a way back on a phone. A receipt that came by email says "Llegó por
  correo · Ver correo", which opens the same email.
- Bandeja follows [Growing lists](#growing-lists).

**Behavior rules (pending from Product).** Product may add a "Falta información"
state here. Until Product defines it, it is not a status.

#### When a read fails

Designed 2026-11-15. #2192 built steps 1 and 2 on the server. Steps 3 and 4
are pending #1681.

1. While the automatic retries run, the receipt stays Leyendo on Todos. The
   person never sees a retry or a failure in that time. The retry rules live in
   [the architecture guide](../../../docs/ARCHITECTURE.md#when-a-receipt-read-fails).
2. When the retries run out, or the failure is permanent, the receipt moves to
   Por resolver as No se pudo leer. The dossier names the reason.
3. The receipt offers one manual Leer de nuevo. It is no longer unlimited.
4. If that read also fails, the person types the data by hand with Escribir los
   datos (#1681).

A read that is not finished 6 hours after the upload also moves to Por
resolver as No se pudo leer. Its own reason says that the reading service was
unavailable, and the receipt did not fail (founder, 2026-11-16, built in
#2192). This reason does not count against the one manual Leer de nuevo of
step 3. The dossier names it "La lectura no terminó"
(`business.attention_short.read_deadline_passed`). The open receipt's failed-read box shows that title, the line "El servicio de
lectura no estuvo disponible. Puedes leerlo de nuevo."
(`business.file_read.read_deadline_passed_body`) and Leer de nuevo (founder
copy, 2026-11-16).

Today, Leer de nuevo has no limit, and each press spends one read.

### Duplicados

Several layers catch a repeated document. Each layer catches a different kind
of repeat at a different moment. The first four run before any read is spent.
The list follows the order a document meets them, as the code at `f9a85da21`
does it.

1. **The same file twice in one upload list.** The web queue drops a file whose
   name, size and last change match a file already in the list for this
   Business. The person sees nothing (#1600). Owner: `add` in
   `web/components/business-app/receipt-upload-queue.ts`.
2. **The same file uploaded again.** The server finds the same bytes already
   saved in this Business. It makes no new document and starts no read. The
   upload row says "Ya estaba guardado. Este es ese recibo." When that document
   is in Eliminados, the row says "Eliminado antes" and sits in a closed group
   with its count, such as "2 eliminados antes". The owner can Restaurar it or
   use Restaurar todos. After the purge, the same bytes save as a new document.
   Owner: `upload` in
   `src/argus/domain/ingestion/documents/service.py`, and
   `web/components/business-app/ReceiptIntakeDialog.tsx`.
3. **The same file by email.** An attachment goes through the same upload
   check, so it makes no new document and no Bandeja row. In Negocio > Correo de
   recibos, the Historial line for that file says "Ya recibiste este archivo"
   when an earlier email brought it, or "Ya habías guardado este archivo" when
   it was saved another way. Owner: `part_repeat` in
   `src/argus/api/email_intake.py`.
4. **The same file by WhatsApp.** WhatsApp is off by default. The same upload
   check runs. The reply is "Ya lo teníamos. Revísalo aquí:" with a link. Owner: `upload` in
   `src/argus/api/whatsapp.py`.
5. **After the read: same purchase.** The read gives comercio, fecha, total and
   moneda. When all four are known and equal those of another open or approved
   document in the Business, the server marks the newer document
   `possible_duplicate`. A restore marks both. The document goes to Por
   resolver as Necesita atención, and the review panel says "Parece repetido".
   Aprobar stays closed until a person decides. Today the panel offers "Ver el recibo ya guardado" and "Es otra
   compra". [After the read](#after-the-read-parece-repetido) replaces those
   buttons. Owner: `flag_receipt_duplicates` in
   `src/argus/domain/business/duplicates.py`, and the `possible_duplicate`
   blocker in `src/argus/domain/business/actions/dossier.py`.
6. **Before Listos: same comprobante.** A purchase with the same supplier RNC
   and NCF as another open or approved purchase stays out of Listos. It shows in
   Por resolver as Necesita atención, with the reason `duplicate`. While every
   such purchase is still open, this layer does not close Aprobar: the first
   accept records the comprobante. Once one is approved, or deleted and still
   restorable, Aprobar is closed. Owner: `same_comprobante` in
   `src/argus/domain/business/actions/fiscal.py`, read through
   `repeated_comprobantes`, and the `duplicate` rows of `bandeja_group.RULE`.
7. **At approval: same comprobante already approved.** The server refuses a
   purchase whose supplier RNC and NCF or e-CF match an approved purchase, or a
   deleted one still restorable. Layer 6 already closes Aprobar for it, so this
   refusal answers an accept sent before that purchase was approved, and every
   Aprobar todos item. A database unique index backs the check. The dossier says "Ya registraste este
   comprobante." with "Ver el registrado". Aprobar todos marks that row "Este
   comprobante ya está registrado". A sale with an NCF already approved gets
   "Este comprobante fiscal ya pertenece a otro registro guardado. Revísalo
   antes de aprobar." Owner: `require_distinct_fiscal_document` in
   `src/argus/domain/business/actions/fiscal.py`, and the refusal in
   `src/argus/domain/business/actions/approval.py`.
8. **In the 606 or 607.** Two records of the period with the same comprobante
   stay out of the file with `fiscal_duplicate_document`. Registros shows "Este
   NCF ya está registrado este mes". Owner: `src/argus/domain/business/dgii_export.py`.

#### After the read: Parece repetido

Designed 2026-11-15, build pending #1676. The founder locked it on the canvas
"Inicio redesign mock", row "Parece repetido" (boards FlujoDuplicado and
FlujoComparar). It changes layer 5 only. Every other layer stays as it is.

1. In the review panel, the amber box says "Parece repetido" with one line on
   why (same comercio, fecha and total) and one button, Comparar. The box has no
   decision buttons. Más does not change.
   Historical since November 23, 2026: the dossier has no amber box. "Parece
   repetido" is a reason beside the status pill, or an item of the problem
   list, and it opens Comparar. See [Receipt detail](#receipt-detail).
2. Comparar turns the same panel into a compare view. It shows a recommendation
   line and a split diff of the main data only: comercio, fecha, total, moneda
   and NCF. There is no Archivo row: the column heads name the files and the
   previews show them. Each column head shows its document's file name, with a
   smaller line under it. Left: "Este · {canal} · {fecha de subida}". Right:
   "{Guardado antes | Aprobado} · {canal} · {fecha}". The server gives the
   channel, the date and the state. The marker sits on the left, right after
   the field name. Only a Diferente row gets a chip: the shared fixed-width
   status chip (`web/components/business-app/foundation/StatusChip.tsx`, the
   same chip as Estado in Registros) in the amber tone of Faltan datos, and the
   row keeps its amber tint. A matching row gets a quiet check, read as
   "Igual". Nothing marks a row on the right. Both documents show in the
   existing preview, with rotate, zoom, full screen and open original.
3. The NCF decides the recommendation. A different NCF means two purchases, so
   "Son compras distintas" is the primary action. The same NCF means the same
   document, so "Eliminar este duplicado" is the primary action. With no NCF,
   the person decides.
4. "Eliminar este duplicado" sends the document to Eliminados with the reason.
   The owner can restore it for 7 days. No extra label sits next to the button.
5. The flow says "documento", not "recibo".

Only the owner sees Eliminar. The server adds a `same_purchase` decision that
deletes the document with a reason, and stores the reason on the deletion
marker.

### Receipt detail

One part uses the centered document viewer. Two parts stack from the top, in server arrival order, each with its part and channel label.

Two joined files are read once, together, and that reading is the record's.
The record keeps what it had until that read lands. While it runs, the record
says "Leyendo…". When the read limit holds it, the record says
"Se lee mañana · Hoy se alcanzó el límite de lecturas.". When it fails, the
record says "No pudimos leer la parte nueva · Nada cambió." and the footer shows
"Leer de nuevo" in place of the accept buttons, when the server offers the read
again. Until that read lands, the record view accepts nothing, by button or by
shortcut. A value a person typed stays. No notice compares one file with the
other.

Every receipt that Cuadrao sorted automatically shows why it was sorted that way.

#### Varias compras (behind a switch, off by default)

Before the first «Crear», the existing frame shows the file name, «Necesita
atención», «Varias compras en un documento», «N de M» and the usual arrows.
No tabs or editable facts. «Compras leídas en este documento» lists each
purchase's merchant, date, page and amount. An unread date or amount says
«Sin dato». Choosing a row moves the existing viewer to its page.

Dueño, Admin and Editor select purchases and use one «Crear» button. It is
disabled when nothing is selected. Dueño and Admin see «Eliminar documento»
on the left when the server allows it. It opens the existing delete dialog,
with no «Más». Lector can view the same list and documents, without
checkboxes, «Crear» or delete. The server supplies action availability in
every role. Unchecked purchases are not created; there is no warning.

The first created document opens in the existing dossier. Normal tabs, counts,
arrows, type detection and editing, acceptance and duplicate handling apply.
If the person chose a type when uploading, each created document starts with
that type. It is not taken from the file's header.
«Esta compra» shows the document's area or, when there is no reliable area, its page. «Original»
shows the whole page. The purchase is lit with a green ring and the rest
of the page is dimmed. Switching to «Original» zooms out in place, with no
motion when reduced motion is on. Page, zoom, rotate and fit move the
spotlight with the page; another page without the purchase stays plain.
Nothing shows on other purchases at rest. On hover, another created
purchase lifts out and shows its name. Clicking it opens that document.
An unticked purchase does nothing here.

«Viene de {{document}} ({{k}} de {{n}})» at the top of Historial, the parent
Search result and the Actividad conversion row open the same parent list.
The parent now shows just the file name, without a status or «N de M». A
created row has the document's status and opens that document, with no
checkbox. The remaining rows can still be selected and created. There is
no close-out button or separate delete. Each «Crear» records one Actividad
row with the number made in that action.

On a cut-off document, gaps use the usual review. «Agregar otra parte»
requires both the Varias compras and Unificar switches and a reliable area.
The server does not offer it without the area. Separar reuses Unificar where
the server offers it. The read takes this document's area with the added part,
not the whole scan. The page fallback is only for viewing.

#### Record dossier, built November 23, 2026 (#2317)

One dossier shows every record. A Bandeja row and a Registros row open the same
frame, `web/components/business-app/ReceiptReviewFrame.tsx`. This section
describes the dossier of a purchase and of a sale as the code draws them at
this date. The server decides every value, every editable field and every
link, as
[the dossier architecture](../../../docs/ARCHITECTURE.md#the-record-dossier) says.

**Frame.** The header uses the server’s title, including when a receipt has no draft. A nameless document reads
"Documento" (`business.document_delete.unnamed`). Line two shows the Bandeja label that the server
gives, and the reasons the record is not in Listos. One reason sits beside the
pill and jumps to its row. Several reasons open a list. A reason that says
whose document it is (#2330) shows who it names in that list, in place of the
row: "Está a nombre de {{name}}", then the number. No row fixes a document of
another Business, so its reason opens the list even alone. A wrong type opens
Más on Venta, or goes to the Tipo row while the form draws it. An accepted
record has no pill. Beside the name sit "N de M" with the jump card, the previous and next
buttons, and the size button. The tray has two sizes. At 1040px the document
stays beside the tabs. At 640px the document becomes the Documento tab. A full
page, which is how a phone shows a record, is always narrow.

**Tabs.** General, Datos fiscales, Detalles and Historial, in that order. A tab
shows the count of problems that wait in it. Every tab stays mounted while
another shows, so a row keeps what the person typed. A notice that an action or
a refetch returned sits over the tab content and shows on every tab.

**The row grid.** `web/components/business-app/dossier/DossierParts.tsx` owns it.
`DossierRow` draws one fact as four columns, sized in `dossier.module.css`:

| Column | Width | Holds |
| --- | --- | --- |
| Label | 148px | The name of the fact. |
| Status slot | 24px | One icon, or the restore button of a linked field. |
| Value | the rest | The value. An empty value reads "Sin dato". |
| Action slot | 72px | The pencil, or the check and the X. |

Every tab uses this grid. No card draws a row of its own. A line under the
value holds a failed save with its retry, or an action that the value offers.

**Status slot.** The slot says its meaning by shape and colour. The words are
the tooltip, which opens on hover and on focus.

| Icon | Meaning |
| --- | --- |
| Badge with a check | A server check passed, such as a verified RNC or amounts that add up. |
| Amber triangle | A warning: a problem the server names, a doubtful read, or a difference in the amounts. |
| Red circle with an X | An error, such as an RNC that the DGII register lists as cancelled. |
| Link | The value follows another fact. |
| ƒ | The value is calculated. |
| Clock with an arrow, receipt, or sparkle | Where a suggested Tipo de gasto or Forma de pago came from: the last choice, the receipt, or the read. |

**Edit in place.** A row that the person can edit shows a pencil in the action
slot on hover and on focus, and always on touch. A click on the value or the
pencil opens the field inside the value's own box, so the row keeps its height
and nothing moves. While the row is open, the action slot holds a check and an
X. The check or Enter saves. The X or Escape cancels. During the save the check
turns into a spinner. A save whose outcome is unknown cannot be cancelled.
After a save lands, the row returns to read mode with the new value. The
check and the X are the whole save UI: no tab of the dossier says "Guardado".
A failed save keeps its error and its retry on the line under the value.

**Pick rows.** Tipo de gasto, Tipo de ingreso and Forma de pago are
`DossierPickRow`. The value
and a chevron are one button across the value and action columns. The list
opens over the form, above the row when there is room. A pick saves at once, so
the row has no check and no X, and it shows the new value when the save lands.
A DGII choice reads as its code and its name, "02 · Gastos por trabajos,
suministros y servicios". A suggestion shows filled, with its source icon
in the status slot. The icon leaves when the person picks a value.

**Linked fields.** A field that follows another fact shows the link icon, and
its tooltip names the source, for example "Sale de Montos". The field stays
editable. An edit overrides the link and removes the icon. A field held apart
shows a restore button in the status slot. Its tooltip is
"Restaurar: " followed by the source value. Restore opens the row with the
source value, and the check links the field again. Servicios and Bienes
restore together. Typing one of them holds that one apart, and the other stays
linked: it shows the rest of the net (Subtotal − Descuento, less the typed
side) with the link icon and the tooltip "Sale de Montos". It shows 0.00 when
the typed side is the whole net and stays blank if a later Montos edit makes
the remainder negative. The last side saved wins; editing Datos fiscales
never changes Montos. Saving a side above the net is refused with "Servicios +
Bienes supera el subtotal". If a later Montos edit causes the same overage,
the edit succeeds and Registros names that reason. Historial shows the linked
side's change with "Sale del subtotal". Servicios and Bienes start from what was
bought, never from the Tipo de gasto: first the side the person last typed for
that supplier, then the reader's kind of the receipt. Goods put the whole net
in Bienes and services put it in Servicios, with the link icon and the tooltip
"Sale del subtotal", or "Sale de Subtotal − Descuento" when the receipt has a
discount. A receipt read as both goods and services starts from its own lines
when those add up to the net or to the total, each side with the link icon and
the tooltip "Sale de Montos". With no source, or lines that do not add up, both sides
stay blank for the person to type one. An accepted record with both blank
shows the existing reason "Falta el monto de servicios o bienes" wherever
Registros and the record list what it still needs.

**Calculated fields.** A calculated value shows ƒ in the status slot. The
Subtotal in Montos shows it when the server calculated it from the Total. Its
tooltip is "Calculado: Total − ITBIS", "Calculado: Total − ITBIS − propina"
with a Propina legal, and "Calculado: Total − ITBIS + Descuento" or "Calculado:
Total − ITBIS − propina + Descuento" with a Descuento: a calculated Subtotal
adds the discount back. That row keeps its pencil, and a typed
Subtotal replaces the calculation. A typed Subtotal shows the same restore
button as a linked field held apart, with the same "Restaurar: " tooltip. The
dossier has one restore control. In a purchase's Datos fiscales, Total
facturado and ITBIS por adelantar show ƒ and have no pencil: the server
calculates them and no person may enter them. Their tooltips are
"Servicios + Bienes" and "ITBIS facturado − llevado al costo".

**General.** Three cards on the tint.

- Comprobante: RNC or Cédula with what the DGII register says, Emisor, NCF or
  e-CF, Tipo de comprobante, and Fecha. The Compra or Venta row shows on a
  purchase only while the kind needs a person. A record with no fiscal number
  says "Sin comprobante fiscal" and offers "Marcar sin recibo".
- Tipo de comprobante sits right under the NCF or e-CF row, on every record,
  read-only, with no pencil and nothing in its status slot. It shows the code
  of the record's own number and its label, such as «E31 · Crédito fiscal»,
  «E32 · Consumo» or «B02 · Consumo». The server reads the type from the number
  (`comprobante_type`), so it follows an edited number. With no number, a
  malformed one, or a code DGII does not define, the row is hidden. The labels:
  Crédito fiscal (E31, B01), Consumo (E32, B02), Nota de débito (E33, B03),
  Nota de crédito (E34, B04), Compras (E41, B11), Registro único de ingresos
  (B12), Gastos menores (E43, B13), Regímenes especiales (E44, B14),
  Gubernamental (E45, B15), Exportaciones (E46, B16), Pagos al exterior (E47,
  B17).
- The NCF or e-CF row warns when its number names another type than its
  document: the receipt's QR, or with no QR the number as the reader read it.
  The amber triangle's tooltip is «Revisa el NCF», and the problem list says
  the same title with no text line. Other digits of the same type raise
  nothing. A record typed by hand has no document and is never flagged.
  Against the QR the record stays out of the 606 until the number is fixed,
  whatever type the number names: an accepted E32 whose QR says E31 shows
  «NCF con error» alone in Registros and counts in «Faltan datos».
  Against the read, Aceptar de todos modos clears it. No card shows it.
- Reporte 606: Tipo de gasto and Forma de pago as pick rows. Neither blocks
  Aceptar. A purchase on a consumer comprobante (E32, B02) has no 606 answers
  (`kept_off_606`): it shows no Reporte 606 card, here or on Datos fiscales.
- A sale shows Cliente in place of Emisor, and Reporte 607 in place of Reporte
  606: Tipo de ingreso and Forma de pago as pick rows. Forma de pago is one
  pick of the form the sale was paid in, never an amount for each form.
- Montos: Subtotal, Descuento when the receipt has one, ITBIS, Propina legal
  when the receipt has one, and Total. Descuento and Propina legal show only
  when the reader read one or a person kept one: no empty row and no add
  button. Descuento shows as a negative amount and is edited like Propina
  legal. Amounts align right and carry no currency symbol. The currency is a
  picker in the card heading, as its ISO code. The Total row carries the
  amounts check: Subtotal − Descuento + ITBIS + Propina legal = Total, its
  tooltip "Subtotal − Descuento + ITBIS = total" or "Subtotal − Descuento +
  ITBIS + propina = total" with a Descuento. Monto facturado (Servicios or
  Bienes) takes Subtotal − Descuento, its link tooltip "Sale de Subtotal −
  Descuento"; Datos fiscales has no discount field.

**Datos fiscales.** `FiscalDeclarationEditor.tsx` draws the declaration in
cards, in the same row grid. `dossier/fiscal-rows.ts` owns which field goes in
which card, the row order and the fields the tab leaves out.

- Reporte 606: Tipo de ID, which follows the RNC and has no pencil, and Fecha
  de pago. Hidden on a purchase on a consumer comprobante (E32, B02).
- Monto facturado: Servicios, Bienes and Total facturado.
- ITBIS: ITBIS facturado, ITBIS llevado al costo, ITBIS sujeto a
  proporcionalidad and ITBIS por adelantar.
- Retenciones and Otros impuestos: each is folded to one line while it holds
  no value, "Sin retenciones." or "Sin otros impuestos.". The heading offers
  "Agregar retención" or "Agregar impuesto", which unfolds the rows, and then
  "Quitar", which folds them again. A card that holds a value cannot fold.
- NCF modificado shows only on a credit note or a debit note. The refund
  question shows only on a credit note.

A sale shows its own rows in the same cards. Reporte 607 holds Tipo de ID,
and NCF modificado on a note. Monto facturado holds one row,
Monto facturado, which follows the Subtotal. ITBIS holds ITBIS facturado.
Retenciones holds ITBIS retenido por terceros, Retención de renta por terceros
and Fecha de retención. The tab leaves out Tipo de ingreso and the payment
amounts, because General owns them. A sale has no calculated row.

One row is open at a time. A field that the server lists and this file does not
name still shows, under Otros impuestos. The tab has no picker for the form:
the record's type decides whether it declares on the 606 or the 607.

**Detalles.** Origen holds Canal, Enviado por and Llegada. Then come Nota and
Archivos de respaldo. Archivo holds Nombre and Tamaño. Both cards use the
origin in the dossier wherever the record was opened. A web upload reads
"Carga web" (`business.dossier.web`) in the record, document pane, history, Bandeja and its channel filter.

**Historial.** `ReceiptHistory.tsx` draws one card for each day, newest first.
The cards are titled "Hoy", "Ayer", and then the date. Every event shows a
full timestamp and, when the server names one, who did it.

- The arrival is one line that names the channel, with the file name under it.
- The revision that creates the record is one line and never a list of its
  values. It is "Leído", by Cuadrao, when Cuadrao read a document or a message.
- A later save is one event, grouped by the saved revision and never by person
  or time. When it changed one field, the event shows the field name, then the
  old value struck in red, an arrow, and the new value in green. A field that
  had no value shows only the new value.
- When it changed two or more fields, the event has no heading. It shows one
  icon, one person and one time, and one line for each field: the name in muted
  ink, then the same change. Every field shows. A screen reader gets one full
  sentence for each field.
- On a phone, that event shows the name and time on one line ("María Peña · 23
  Dic 2026, 9:40 a.m."), with the fields below at full width. The list's own
  width decides, below 520px. A long name wraps and never narrows the fields.
- A cleared field shows the old value struck and "Sin dato" in neutral gray:
  `#56635e` on `#ECEAE3`, and white/70 on white/10 in dark. It is never green.
  This also holds inside "Datos del 606 guardados".
- A save in Datos fiscales is one event, "Datos del 606 guardados", that lists
  the changed fields the same way. It shows two changes, and the rest wait
  behind a button.
- A change of Compra or Venta is one event named Tipo. The 606 answer, "RNC
  verificado", a note and a supporting file are each their own event too, even
  when the same save changed other fields.
- A long value wraps inside its event at every width.
- "Aceptado", with "Pasó a Registros" under it, is the one place an accepted
  record says so.

**Footer.** `ReceiptReviewFooter.tsx` draws one shape. Más sits on the left and
the actions sit on the right.

- Más holds the less frequent actions: Agregar nota when typed notes are on,
  Agregar otra parte or Separar only when the respective server action is available,
  so Agregar otra parte hides while the Business's reading is off. A file the
  Business already holds answers "Ya estaba guardado.". Separar puts back both
  records as they were before the join and asks first when changes made by hand
  would be lost,
  the Personal switch, "Incluir en el 606" under it on a Personal record the
  606 question applies to (`fiscal_question_applies`, from the server), the
  Venta switch when the server lets the type change, and "Eliminar documento"
  last, in red. A purchase on a consumer comprobante (E32, B02) has no 606
  question: it never shows "Incluir en el 606" or "¿Incluir en 606?". The Venta switch is drawn as the
  Personal row. Turning it on makes the record a sale and shows the toast
  "Ahora es una venta. Va al Reporte 607." with Deshacer. When the change
  would clear answers the record holds, a confirm names them first. Historial
  records the change as one line, "Tipo: Compra → Venta".
- While the record is open, the right side holds Aceptar as the secondary
  button and "Aceptar y siguiente" as the primary one. The last document of a
  list, a record opened with no list, and a record that has no receipt show
  one primary Aceptar. ⌘↵, or Ctrl ↵ off Apple keyboards, runs the primary
  button. The verb is always "Aceptar", whatever the record is: an expense, an
  income or a refund.
- "Aceptar y siguiente" opens the next waiting record at once and the approval
  finishes behind it (#2676). Its row keeps the server's label until the
  change check brings the answer. While the approval is out, that record takes
  no accept and no edit. An approval the server did not record shows on the
  open record with that record's name, its line
  (`business.dossier.approval_failed`, or `business.dossier.outcome_unknown`)
  and "Abrir registro" (`business.search.open_record`).
- An accepted record has no accept button.
- While a row holds an unsaved edit, the accept buttons are disabled and a
  line between Más and the buttons says which rows to save or cancel.
- A document that is being read, is held for tomorrow, or could not be read
  has no Más. It shows a red "Eliminar documento" button with its label on the
  left, and the recovery action on the right. In the narrow size the button
  shows only its icon. The delete confirmation shows "Sin dato" for a missing
  counterparty, date, total or file name.

**Accepting over a problem.** Aceptar on a record with reasons opens the
header's problem list with every reason. Each row jumps to its field,
"Parece repetido" opens Comparar, a wrong type opens Más on Venta, and a
document of another Business leaves the list open. The list has no other button. "Aceptar de
todos modos" shows only when the server offers the accept
(`approval_available`): every reason is one a person may accept over. A
possible repeat nobody settled, or a comprobante already approved, is never
one. Without that button the heading
reads "Corrige N dato antes de aceptar" (`business.dossier.confirm.placeholder.blocked_one`).
On the server, `bandeja_group` owns which reasons a person may accept over,
the dossier's `approval_available` owns whether the accept goes through, and
the accept obeys both. When the server refuses an accept that a
person can resolve, such as a repeat marked after the record opened, the same
list opens with the reasons the server names. While the record is being read
("Leyendo…"), Aceptar is off.

**Removed on purpose.** Do not bring these back.

- A second read-only form for accepted records. An accepted record edits in
  the same rows.
- Reabrir, and any edit mode.
- The word "Guardado" after a save, in any tab, and a picker for the 606 or
  607 form in Datos fiscales.
- "Aceptar ingreso" and "Aceptar reembolso". The accept verb is "Aceptar".
- The form-level Guardar and Cancelar in Datos fiscales, its help paragraph
  and the DGII column names as labels.
- The "Falta para aprobar" box, the red line under a row, the row dots and the
  text tags "sugerido" and "revisa esto". The status slot carries all of them.
- The Business name, the total and the origin line in the header.
- The "Aprobado" pill on an accepted record, the recorded card and revision
  numbers in copy.
- The e-CF checks card. Its results show only in the row status slots.
- The separate panel for a record with no draft, and the separate Registros
  panel for notes and attachments.
- In Datos fiscales: Monto Propina Legal, because Montos owns it, and ITBIS
  percibido and ISR percibido, because the server refuses any perceived amount.
- A funding row on a clean record. Forma de pago in the report card is the one
  payment fact on screen. A funding row shows only while the server waits on it.

**Historical.** The line below was the whole section before November 23, 2026.
The section above replaces it.

> **Behavior rules (pending from Product).**

### Negocio

Built December 6, 2026 (#2728, #2742). Negocio is the settings page of the
selected Business. How it is built lives in `docs/ARCHITECTURE.md` § Negocio.
Every fact, rule and limit on the page comes from the server.

**Tabs.** One segmented control, in this order. On a phone the tabs scroll
sideways. The address keeps each tab: `?view=business&tab=<key>`.

| Tab (es-419) | Key in the address | Who sees it |
| --- | --- | --- |
| Perfil (`business.settings.tab_datos`) | `datos` | Everyone |
| Recepción (`business.settings.tab_correo`) | `correo` | Everyone |
| Acceso (`business.settings.tab_equipo`) | `equipo` | A person with `manage` |
| Propiedad (`business.settings.tab_propiedad`) | `propiedad` | A person with `assign_owner`, while the lifecycle switch is on |

- A link to a tab the person does not have shows Perfil. The old
  `?view=access` link opens Acceso.
- The tabs sit above one column, 50rem wide at most, at the left edge of the
  canvas. There is no checklist and no second column. The setup guide on Inicio
  is the only guide.

**Rows.** Each fact is one row: the label on the left, the value beside it and
the control on the right. Rows follow the edit-in-place rule in
[Receipt detail](#receipt-detail).

- The pencil appears on hover and on keyboard focus. Touch screens always show
  it. Its name is "Editar · <label>".
- One row is open at a time. Opening another row closes the open one.
- One save is on its way at a time. A row or the RNC step asked for meanwhile
  opens when the save lands. A pick stays off until then, and an open row
  keeps its text. A save that fails keeps its row open and drops the wait.
- Guardar sends that one field. The row closes on the server's saved value and
  shows no toast. A phone number takes the server's saved form when the field
  is left.
- A refused value says why on the line under the field. A failed save keeps
  the text and offers Reintentar on that line. A save that lost to a newer one
  says "Este perfil cambió. Revisamos la versión actual."
  (`identity.business_profile_conflict`).
- An empty row says "Sin agregar" (`business.settings.profile_pending`).
- Unsaved text holds every way out of Perfil: another tab, another screen. The
  alert asks "¿Descartar los cambios?" with "Seguir editando" and "Descartar
  cambios".

**Perfil.** The Business mark, its name and "Cambiar imagen" head the tab.
Three groups follow.

| Group | Row | Control |
| --- | --- | --- |
| Identidad y datos fiscales | Nombre del negocio | Edit in place. An empty name cannot be saved. |
| Identidad y datos fiscales | RNC or Cédula, with the help "Va en tus reportes fiscales." (`business.settings.profile_tax_id_help`) | "Editar" opens the RNC's own step |
| Identidad y datos fiscales | Razón social, with the help "El nombre registrado en la DGII." (`business.settings.profile_legal_name_help`) | None. The registry gives it. |
| Identidad y datos fiscales | País de operación | None |
| Ubicación y contacto | Dirección del negocio, Provincia, Municipio, Correo del negocio, Teléfono o WhatsApp | Edit in place. Provincia and Municipio are picks, and a pick saves at once. |
| Presencia del negocio | Sitio web, Descripción breve | Edit in place |

- The RNC row's label is the kind the server names for the saved number: "RNC"
  or "Cédula". With no number the label is "RNC o cédula"
  (`business.dgii.tax_id_label`) and the row says "Agrega el RNC o la cédula
  del negocio." (`business.settings.profile_identity_empty`).
- Razón social shows the confirmed name with the Verificado tag. A number with
  no confirmed name shows the Sin verificar tag.
- Municipio waits for a Provincia. A Business outside the Dominican Republic
  types both.

**The RNC's own step.** A centered dialog, and a sheet on a phone, titled
"Identidad y datos fiscales" with the Business named under it.

- One field, "RNC o cédula (Opcional)". There is no picker. The hint is "9
  dígitos. Puedes usar guiones." until the person types a tenth digit, then
  "11 dígitos. Puedes usar guiones."
- The server names the kind. "RNC" or "Cédula" appears inside the field once
  the server answers for a whole number.
- A number that is neither 9 nor 11 digits says so when the field is left:
  "Un RNC tiene 9 dígitos. Una cédula tiene 11 dígitos."
- The registry's answer shows under the field. "Usar «<name>» como nombre"
  takes the Razón social as the Business name.
- "Guardar cambios" saves the number, then confirms the Razón social. The
  toast says "Datos guardados." and, when drafts moved to Ventas, how many.
- A number that another Business of this person holds opens that Business on
  this same row.
- Emptying the field removes the number.

**Recepción.** This tab holds facts of the Business only. It has no WhatsApp
row and no Carga web row: a number belongs to a person, and Ajustes owns it.

- The reading row: "Leer mis documentos automáticamente" with the sentence the
  server sends and a switch. Only a person the server lets change it
  (`can_change`, which follows `approve`) gets the switch.
- Everyone else reads the state: "Lectura de documentos activada." or "Tus
  documentos se guardan sin leer. El dueño del negocio puede activar la
  lectura."
- Correo and Remitentes show only while the server offers email for this
  Business. See
  [One receiving address](#one-receiving-address-across-business-surfaces).

**Acceso.** See
[Business roles in Acceso](#business-roles-in-acceso-built-november-27-2026-2494-2501).

**Propiedad.** Two blocks, each with a title, one sentence and one button:
"Traspasar negocio" and "Cerrar negocio". The tab shows for the selected
Business only. A Business with another Dueño has no Traspasar block. Each
button opens its dialog, and closing the dialog returns to Propiedad.

**Roles.** The server's permissions decide, never the role's name.

| Role | Perfil | Recepción | Acceso | Propiedad |
| --- | --- | --- | --- | --- |
| Dueño | Edits every row | Switch | Yes | Yes, with the switch on |
| Administrador | Edits every row | Switch | Yes | No |
| Editor | Reads | Reads the state | No | No |
| Lector | Reads | Reads the state | No | No |

A person who can read and cannot change a tab sees one line above it, with a
lock: "Solo el dueño o un administrador puede cambiar estos datos."
(`business.settings.read_only`). The tab then has no pencil and no button.

**States.**

- Loading: the rows appear when both Perfil reads answer. A tab opened before
  shows its kept answer at once.
- Failed read: "No pudimos cargar tu negocio" with its reference and
  Reintentar.
- No access any more: "Este negocio no está disponible con tu acceso actual."
  with no Reintentar.

**From the setup guide.** A step on Inicio opens its tab with the control that
finishes the step washed and in focus. The wash is a green wash behind the
row that fades by itself in 2.4 seconds. It plays again on every jump. With
reduced motion it does not fade.

| Step | Lands on |
| --- | --- |
| RNC (`fiscal_identity`) | Perfil, "Editar" of the RNC row |
| Lectura (`receipt_reading`) | Recepción, the switch |
| Equipo (`team`) | Acceso, "Invita a colaboradores" |

Linking a WhatsApp number without an RNC lands on the RNC row the same way.

### Month close

A month without receipts shows as empty, never as a closed month at RD$0.00.

**Behavior rules (pending from Product).**

### Registros

The row anchor returns focus in its own list. Changing the list from Registros clears the old anchor silently. Browser history and links restore the destination list and its own anchor together. Only a server answer for the record itself can say the record is gone.

Registros lists the accepted records of the selected Business, one row per
record: purchases on Compras and sales on Ventas. A document still in the
Bandeja is not in Registros. The server answers every row, count, total,
status, option and column, and the web draws them, as
[the Registros architecture](../../../docs/ARCHITECTURE.md#registros) says.
The field dictionary owns each column's name, default place and rule
([Registros columns](../../../docs/specs/field-dictionary.md#registros-columns))
and what each summary card counts
([Score cards](../../../docs/specs/field-dictionary.md#score-cards)).

**Screen.** From top to bottom: the Registros guide card until the person
dismisses it, the Compras and Ventas tabs, six summary cards, the toolbar and
its chips, then the table and its page footer. Compras is the default tab. The
tabs reuse the Bandeja's tab component, and the cards and the table follow the
selected tab. On a phone the heading and Agregar sit at the top of the screen.
From the tablet stop up, the top bar holds Agregar. Until the first answer
arrives, each part keeps its place and size under the shared delayed shimmer,
and the pending table keeps the visible columns, row height and footer.

**Summary cards.** Two rows of three: the amount before ITBIS, ITBIS and
Cantidad, then Bienes, Servicios and Faltan datos. The first card names the
tab: "Compras sin ITBIS" or "Ventas sin ITBIS". Each card puts its icon and
label at the top, the large value below and a helper at the bottom. Money
shows its fractional digits smaller and raised, and screen readers hear the
full amount. A value the server does not know is a dash. A sum that leaves out
unknown amounts says "Parcial".

Faltan datos is the only card that acts. A click, Enter or Space selects the
records with missing data (`ready: false`), and a second press clears that
selection. The card shows a filter icon at the bottom right, filled while
active, with hover and focus states. It is disabled at zero unless it is
active. The other five cards have no click, cue or tab stop. Faltan datos
counts incomplete records, not everything held out of the file: a complete
USD purchase still waits for a rate. A saved split over the net shows
"Servicios + Bienes supera el subtotal" on hover or focus; an older
both-typed split short by more than a cent shows "Los montos no cuadran".
Both are named reasons under the existing "Falta 1 dato" pill when alone.

**Toolbar.** Vistas, search, the period, Moneda and Filtros, then Exportar
registros and the view options. From the tablet stop up, search lives in the
top bar, scoped to Registros, as
[Top bar, canvas and search](#top-bar-canvas-and-search-approved-october-28-2026)
says. A phone keeps its own search field, and Cmd K focuses it unless an
overlay is open. Vistas and the view options show
only from the desktop stop up. The period opens on the latest month that has a
dated record, named by its month and year. Moneda offers DOP, USD and EUR,
without search. Registros always shows one currency: the one the address or a
view names, else the Business's `records_default_currency`, DOP today. A new
currency clears both amount limits and never converts.

**Filters.** Filtros holds the optional groups (#2459). Compras offers Adjunto,
Monto, Emisor and Tipo de gasto. Ventas offers Adjunto, Monto and Cliente.
Adjunto is Cualquiera, Con documento or Sin documento. Con documento means the
record keeps at least one file, the original included. It says nothing about
review, the DGII or payment. Monto takes Desde and
Hasta in the selected currency. Emisor or Cliente lists the names the server
offers for the tab. Tipo de gasto lists the DGII's fixed set of expense types
and Falta. Filtros has no status group: the Faltan datos card is the one status
control.

Registros, Bandeja and Actividad share one Filtros frame (#2672): `FilterPanel`
and `FilterFrame` in `web/components/business-app/foundation/FilterPanel.tsx`
own the trigger, the desktop popover, the phone sheet, the section rail with
icons and active dots, the section heading, the phone back button, and the
footer with Limpiar filtros and Aplicar. Each screen gives only its sections,
their content, its clear rule and its apply. No section has its own Limpiar,
and Limpiar filtros is disabled when nothing is selected, on all three screens.
On a phone, Filtros is a full-height sheet: the section list opens one
section, Aplicar commits, and closing discards the draft.

Each active choice shows a chip under the toolbar, with Limpiar filtros beside
the chips. A chip's x clears its choice. The count on Filtros counts every
chip. Limpiar filtros clears every chip and keeps the tab, period, Moneda and
search. Two chips come from outside the menu: "Estado · Faltan datos" from the
Faltan datos card, and "Datos fiscales: Faltan" from Revisar in the export
dialog.

**Table.** The desktop table follows [Dense tables](#dense-tables). The first
shown column stays pinned when the table scrolls sideways.

- RNC o Cédula draws in monospace with tabular figures.
- Estado is the one status column. A row with nothing missing shows nothing,
  and no row says Listo. A row with gaps shows one amber chip, "Falta 1 dato"
  or "Faltan N datos" (#2465). Its tooltip lists every reason in the server's
  order, and the row's accessible description carries the same list. A row
  whose status the server did not send shows a dash read as "Estado no
  disponible".
- Every other empty cell is a dash (#2453), also a Tipo de gasto or Forma de
  pago the person has not answered. Estado is the one cell that names a gap.
- Notas shows the note on one line, cut short, with the whole note on hover.
  A click opens the record on Detalles at its note card. An empty Notas cell
  is a dash that turns into a pencil on row hover when the person can add a
  note.
- Adjunto counts supporting files only (#2811): a file icon and how many.
  The original document does not count. Its hover says "Detalles · Archivos de
  respaldo", and a click opens that card. With no supporting file the cell is
  a dash that turns into a "+" on row hover when the person can add one.
  Adjunto adds evidence to the record. It never makes a new record; a new
  document comes in through Agregar.
- Amounts show in the row's currency. A missing amount is a dash, and a known
  zero stays a number.
- Fecha shows the day with its year in the selected language, such as "25 oct
  2026", and never moves with the device's time zone.

A row opens its record in the same dossier the Bandeja opens. Back on the
list, focus returns to that row. A record that is no longer in the list says
so once, in a toast.

**View options.** The sliders button has two tabs, Columnas and Altura de
filas. Columnas lists every column the tab offers. The person can show, hide
and move any of them, and the box of a column whose hiding would leave a table
empty is off. A column moves by drag, by its arrows or by keyboard: Space grabs
and drops, the arrow keys move and Esc cancels. A grabbed column has an outline
and a tint, and a drop marker shows where it lands. Altura de filas offers
Compacto, Normal and Amplio. "Restaurar valores iniciales" returns to the
server's default layout. The layout is part of the table's request, so the
address and saved views keep it; Registros does not read the account's
`table_density`. A layout change keeps the current page. Column choices do
not change the phone list.

**Sorting.** Fecha, Total and the Emisor or Cliente column sort from their
headers. Only the sorted column shows an arrow and `aria-sort`. Fecha starts
newest first, Total largest first and the name from A to Z, and a second click
reverses it. A narrow table offers the same six orders in an Ordenar picker.
The server sorts the whole filtered list before it cuts a page, keeps missing
values last in both directions and breaks ties by row. Sorting by Total needs
every row in one known currency; otherwise the list stays in date order and
says so. A new sort returns to page one.

**Pages.** The footer shows the range, such as "1–25 de 80 registros", the
page buttons and 25, 50 or 100 rows per page.

**Saved views.** A view is a one-click shortcut to a set of filters (#2918).
Vistas keeps the person's named views for this Business on the server. A
view holds the tab, Moneda, filters, search, sort, columns, row height and
page size. It never holds the period: the month chooser alone owns it.
A view belongs to the tab it was saved on. Vistas lists only the views of the
tab on screen, Compras or Ventas, and a view is never active on another tab.

- A click on a view applies it to the month on screen. The button shows the
  view's name, the view shows a check, and the Vistas bookmark fills green.
- The default table is the one Registros opens with, on the tab on screen: no
  filters or search, and the server's columns, order and Moneda. It is never
  a view.
- The active view is the first view that equals the table, the period
  aside. Filters set by hand that equal a view make it active. A stored view
  that equals the default table never turns on. Nothing stores the active
  view, so reload and Back show the view the table equals.
- New or changed rows keep the view on. A change to a filter, the search, a
  column or the order turns it off, and the button goes back to Vistas.
- A click on the active view turns it off and returns the default table, on
  the tab and in the month on screen. It never changes the tab. The button
  goes back to Vistas.
- "Limpiar filtros" clears the filters only. A view whose columns or order
  stay on screen stops matching and turns off.
- "Guardar vista actual" shows only when the table differs from the default
  table and from every view of the tab, so two views never hold the same
  table. Two views of one tab cannot share a name.
- Each view has rename and delete on hover. Delete keeps the filters on
  screen and offers Deshacer in a toast, which brings the view back.

**Empty lists.** A selection with no records shows the first-run empty state
for the tab. Filters with no match offer to clear them. A search with no match
offers to clear the search.

**Export.** Exportar registros sits in the toolbar at every width, and the
search command of the same name opens Registros with the same dialog (Lucas,
November 8, 2026). The dialog is centered on a desktop and a sheet on a phone.
Its title names the tab: "Exportar compras" or "Exportar ventas". It holds one
summary line, the option cards, the settings of the chosen card, Formato
(Excel or CSV) and the green action with its count. With no records the action
is off and the dialog says so.

- "Lo que ves" exports the table as the person sees it: its filters, search
  and columns. Both tabs offer it (#3010). The Columnas line
  counts the table's columns, and Editar opens the column choice inside the
  same dialog with a back arrow. A column the file always holds stays checked.
  Monedas offers every currency or only the screen's. An amount range ties it
  to the screen's currency.
- "Formato DGII 606" on Compras and "Formato DGII 607" on Ventas export the
  period's lines in pesos (#3010). Ventas retains all sales in the table;
  E-series and B02 below the detail threshold do not count as pending.

Notices sit inside the chosen card, only when their count is above zero, 10px
apart. Each action sits in its own column at the right, and the text wraps on
the left. Exportar fits on open and keeps that frame as preview counts arrive.
It reserves one notice slot while loading. Additional notices scroll inside
the body while the download action stays in the footer.

- The 606 card names the suppliers whose RNC is not active or not verified,
  with Ver proveedores.
- The fiscal card counts the records it leaves out for missing fiscal data
  (`dgii.pending_fiscal_count`), with Revisar. Revisar closes the dialog and
  shows that tab and period in pesos with `fiscal_data: missing`, the other
  filters and the search cleared. That selection is the chip "Datos fiscales:
  Faltan". A purchase's Total mismatch still shows "Los montos no cuadran" in
  review, but does not by itself leave the purchase out of the 606. The 606
  has no Total column and keeps the saved fiscal amounts.
- The fiscal card counts the foreign-currency records it leaves out until they
  have a rate. The summary counts both kinds (`dgii.pending_count`). Table
  filters do not change these counts.
- Both cards say how many documents of the period are still in the Bandeja:
  "N comprobantes de este período siguen en la Bandeja." (#2417). A person who
  can prepare gets "Ver en Bandeja". The count covers purchases and sales, and
  it never blocks the export.

The action asks where to save when the browser can. Then the dialog closes and
the [upload island](#upload-island-built-november-27-2026-2496) shows the
export (#2517). A finished file says so in a toast: "Guardado.", or "Listo.
Revisa tus descargas." with "Descargar de nuevo". The island leaves without a done check. Close-dialog downloads keep their result in each row, without a toast. A failed file turns the
island red, and a click reopens the dialog at its error with Reintentar.
Without Save As on a desktop, one guide card says where downloads go. Closing
it fits the open dialog again. Amounts keep their currency and are never
converted. The period ZIP has no place in
Registros: only closing a Business downloads it.

**Phone list.** A narrow table becomes a list. A row shows the name and the
amount on its first line, and Compra or Venta, the status chip and the date on
its second. Notas and Adjunto stay at the right of the row as icon buttons,
apart from the button that opens the record. Ordenar sits above the list.

**Bank matching, off by default.** The igualar parts wait behind
`businessBankMatchingEnabled`, default off. With it on, the screen shows the
bank's movements to igualar. The routes and their words live in
`docs/contracts/business-bank-matching.md`. Lucas decided these on October 21,
2026:

- The verb is **Igualar**, and the segments are **Por igualar**,
  **Igualadas** and **Todas**. Por igualar groups Sugerencias, Falta
  comprobante and Comprobantes sin movimiento.
- Version one is one movement to one document, plus "no lleva comprobante"
  with a reason (Cargo del banco, Entre mis cuentas, Compra informal,
  Personal). Splits, abonos and partial matches come later.
- Igualar also marks the document pagado or cobrado. The server writes it;
  the screen reads the state again after each decision and never moves a row
  itself.
- A row's state is a gray shape icon, its word on hover and for screen
  readers; the tray shows the full word. Red is for errors only.
- The last column is the igualar slot: "¿Este?" on a suggestion, the proof's
  icon once igualada, a round "+" when proof is missing.
- Igualar sugerencias is the screen's primary and walks the suggestions in the
  tray, most confident first. Igualadas in a row share one toast with one
  Deshacer, offered only when the server can take a decision back. A failed
  decision says so in the tray with Reintentar and its reference.
- The totals (Entradas, Salidas, Por igualar, Igualadas) are the server's,
  exact, one per currency. A total the server does not serve reads "-".

## 7. Voice

Placeholder until Product sends final wording. Lead with the answer, put the
number first and show RD$ explicitly. The examples below are placeholders, not
approved copy:

- PLACEHOLDER: "Te faltan 3 documentos de octubre."
- PLACEHOLDER: "No pudimos confirmar el proveedor. Revísalo antes de exportar."

### Facturación, 26 December 2026

Issue #3080 is the contract: every state, with its words and its buttons. This part says how
the screens are built. They are the connected screens, which a Business has while invoicing is
on. [The full invoicing shell](#the-full-invoicing-shell) shares their components and shows more.

Two sections share one switch, «Facturas» and «Clientes». On a phone the page's name and the
button to create share the first row, and the search stands beside the settings. From the
tablet stop up the top bar holds the name and the search, and each list has its button to
create at the right of its toolbar. A list shows that button once: before the first entry it is
in the message in the middle. Typing in a search asks the server 150 ms after the last key. A
tab, a page, a date and an opening ask at once.

A row opens a panel beside the list, so another row opens straight away. Its foot has «Más» at
the left and one green button at the right. On a phone the panel is a sheet over the page, its
buttons are 48px high, and a notice sits inside it, 16px above them. When the panel closes, the
focus goes back to its row, or to the row that took its place. The second click of a double click
counts only on the screen where the first one landed, so it does nothing to a panel or a list
that the first one opened.

One question guards typed work (`useLeaveQuestion`). The X, Escape, the back button, another
row, another section and another screen all ask, every time. A save, an untouched form or
«Cancelar» in a customer's form never asks. Pages, their size and their count look and work as
in Registros, outside the frame of the list.

#### The list of invoices

It has four tabs: «Todas», «Por resolver», «Borradores» and «Emitidas». «Por resolver» holds
the rejected invoices and the ones sent with no answer. It shows only while it holds one, and
when the last one leaves, the list goes back to «Todas». «En proceso» lasts seconds, so it is a
word on its row and never a tab. The server owns what each tab holds and its count. A count
follows the dates and nothing else, so a search or another tab never changes it.

The columns are Factura, Cliente, Fecha, Vence, Total (RD$) and Estado. A draft has "-" for its
number, and an invoice paid at once has "-" in Vence. The list asks for every currency. A row
that is not in pesos writes its own currency beside its amount, no screen offers a choice of
currency, and a draft keeps the one it has. The status is the app's own pill: «Emitida» green,
«Rechazada» red, «Sin respuesta» amber, «En proceso» and «Borrador» grey. One invoice says its
status in the singular; the tabs stay plural.

Each invoice is a card on a phone, and wherever the table would lose a column: the name and the
amount with its currency, then the status and the date. A phone shows the date filter only
while it is on.

Before the first invoice, three cards and one message with its button stand where the rows go.
The cards open the details of the Business, a new customer and a new invoice. They never say
that a step is done.

#### Clientes

It has two tabs without counts, «Activos» and «Archivados». A row shows the name and, under it,
the email, else the phone, else «Sin datos de contacto»; the search finds a phone too. The table
has Cliente and Última factura, and the settings can add Fecha de creación. A phone shows cards.
A fact that nobody knows is a dash. A change to a customer never rewrites a saved invoice.

Agregar cliente is a centered dialog that starts on the name. A customer's details and edit
share the panel. One form serves the dialog, the panel and an invoice: name, RNC o cédula,
phone, email and address. The gaps between fields are equal, and a message takes room only
while it shows. A field is checked when the person leaves it. The fields for numbers take no
letters. The server owns the phone rule: it answers when the person leaves the phone, and a save
never waits for that answer.

An open customer has «Archivar cliente» inside «Más», and the green «Editar». An archived one
has «Restaurar» alone. Archiving asks in the confirmation window, closes the panel and leaves a
notice with «Deshacer».

#### Crear factura

On a computer the panel is wide: the form at the left and, at the right, the invoice as it is
typed. The button in its header makes it small, and then the invoice shows only on Revisar,
under the words. A phone has a sheet with one question at a time. A line in four parts shows the
step. The foot of a phone has «Total con ITBIS» and one green button, and in step 1 only the
button. The foot of a computer has «Guardar borrador» at the left, and «Volver» and «Siguiente»
at the right; on Revisar it has only «Volver». On a phone `<` in the header is «Volver». Every
amount comes from the server, half a second after the last key. An amount shows only beside the
lines that it was calculated for. After a change "-" stands in its place and keeps its room, so
nothing moves, until the answer for the new lines comes. The saved lines show the saved amounts
at once.

Each step starts at the top of its panel. The focus goes to the first field with a problem, else
to what the person answers first, else to the heading. On a phone step 1 opens no keyboard by
itself.

1. **Cliente.** One field searches the saved customers, and its last row is «Agregar cliente». A
   tap on a customer goes on to step 2. Coming back shows a card with «Cambiar» and «Editar».
   A new customer and «Editar» open the form of Clientes, where «Contacto y dirección» stays
   closed until it holds something. «Volver» goes from the form to the search, or to the card.
   An edit stays on this invoice. A new customer joins Clientes with the next save.
2. **Detalles.** One line is open at a time, and a finished one folds to one row. «Cantidad»
   selects its value when it takes the focus. One chip names the line («Producto · Litro · ITBIS
   18%») and opens Producto or Servicio, the unit and the ITBIS. Only a product has a unit, and
   `shared/cuadrao_shared/invoice_lines.json` owns the list. «+ Descuento» opens an amount. The
   bin shows only when there is more than one line. With the most lines that an invoice takes,
   «Agregar otro producto o servicio» is off and the line under it says how many it takes.
3. **Condiciones.** Each type of invoice has one line of help. «RNC o cédula del cliente» shows
   for Crédito fiscal, or when the server asks for it. «A crédito» opens «Vence en» with 7, 15
   or 30 days or «Otra fecha», and writes the date in words. Fecha, Tipo de ingreso,
   Instrucciones de pago and Nota para el cliente are quiet rows; one is open at a time.
4. **Revisar.** The next part.

#### Revisar

A saved draft opens here, and so does «Editar» of a rejected invoice. Opening it saves what
changed, and the server reviews that saved version. The heading says what happened, the lines
say what to do, and each state has one green button. On a computer they stand in the middle of
their column, beside the invoice. On a phone they stand above it, and the button is in the foot,
with the total beside it only while the invoice can go out. The green corners stand around the
whole invoice in the same states.

- Each missing detail is a row with its reason. The row opens its step on that field, and
  «Completar» opens the first one. The pencils of the invoice open their step. Both ways out of a
  step that Revisar opened come back to Revisar.
- «Emitir factura» can be used only when the server says the invoice can go out, and one tap
  issues it. No other screen has that button. While the server checks, the button is off in its
  place. While a save or a send runs, the pencils, «Volver» and the X stay in theirs and do
  nothing.
- A tap counts only after the button has shown, ready, for 600 ms, with nothing written under it.
  A press before that starts the 600 ms again. The click of such a press never sends, however
  long the person holds it, and neither does a press that began on «Emitiendo…» or on «Consultar
  estado». So a tap meant for the button that was in its place sends nothing. Enter sends only
  from the button itself.
- When a tap gets no answer, Revisar keeps «Emitiendo…» for 3 seconds and then reads the invoice.
  If nobody answers, it offers only «Consultar estado»: no pencil, no «Volver» and no second
  send. Closing the editor after such a tap goes to the list, which is read again.
- The version that the person saw is the one that goes out. When another person saved a newer
  one, Revisar shows that one and asks for a new tap; it says so to a person who had seen the
  older one. When another person already sent it, the open invoice takes its place and says so.
- What Revisar says takes the focus when it has news, and is read out.

#### The open invoice

It is the panel of the finished dossier. Its title has the status, and above the invoice stand
the lines that say what happened. The stage that the server names owns the status, the tab and
the button: «Compartir factura» on a phone or «Descargar factura» on a computer, «Editar» for a
rejected invoice, «Revisar» for one that turns out not to have been sent, and «Consultar estado»
at once for «Sin respuesta», and for the others only when the automatic reads end without an
answer. A tap while a read runs waits for that one. After the send those come at 5, 10, 15, 25,
45 and 90 seconds. A phone reads the PDF when an issued invoice opens, so the tap can share it at
once. A computer reads it only when asked.
`DgiiAnswer` draws the reason of the DGII with its code, here and on Revisar.

A Lector reads and has no buttons. A line that asks to edit or to issue shows only to a person
who may do it.

#### The invoice on the screen

`InvoicePaper` is the one component that draws a real invoice: beside the form, on Revisar and in
the open invoice. It draws what the server says and calculates nothing. An amount that nobody
knows yet is "-". Its own width picks the layout, never the width of the screen. From 540px the
lines stand in columns. Under 540px, and at any width with an amount of ten million or more, each
line reads as its name, how many at what price, and its amount. The green corners mark the part
that the person works on, from the desktop stop up. The pencils sit on the edge of a wide
invoice and inside a narrow one. Revisar shows the copy that the server reviewed. After a send it
is the copy that went out, with the name that the Business had then. A rejected invoice that the
person corrected still shows the copy that the DGII rejected; «Editar» opens what is saved now,
with no number. The heading is the trade name that the DGII list has for the Business, else its
legal name, written once. While nobody knows either it is "-", never the name that the Business
has in the app. A person's tax number reads «Cédula». A sheet with no number keeps the room of
the three lines of the Business, so it does not move when they arrive. «Ocultar montos» hides its
amounts too.

`invoice-hidden-pieces.ts` lists the pieces that the connected screens do not draw: «Para»,
«Cc» and «Mensaje» on Revisar, «Cobros», «Correcciones» and «Envío» in the open invoice, the
column «Por cobrar», the cards «Facturado», «Cobrado» and «Por cobrar», the section
«Programadas», and the choice of currency in the list and in the editor. They are hidden, never
deleted.

#### The full invoicing shell

The full invoicing shell is the approved picture of the whole of Facturación, with made-up data
(`InvoicingPreview`). The connected screens grow into it. It shares the lists, the
customer's form, the frame and the steps above, and it shows every piece that the connected
screens hide. #2937 owns what it takes from here next. Until then it differs in this:

- `InvoiceDocument` draws its invoice, and the shell adds up its own amounts.
- Its list groups Moneda | Total | Por cobrar, with one currency filter. Its cards show only in
  Todas and follow the filters across pages: two currencies, and a dossier for the rest. An
  amount never changes currency.
- Its step 4 prepares an email. An underline tab bar shows the invoice or the email, and quiet
  links open the other steps.
- Programadas makes drafts on a date, from a saved draft. Paused schedules and archived
  customers stay visible. A date is planned, not proof that the draft was made. Month-end and
  leap-year dates keep their day. Issuing by itself is a choice only when it is ready, and
  otherwise says what is missing.

Empty states use the invoice, customer and calendar drawings in `web/public/images/invoicing/`,
at one size and with one spacing. Do not reuse the notification bell for them. First use offers
the button to create, an empty tab is quiet, and a filter with no result offers to clear it.

### Bandeja working direction, 26 October 2026

These notes are history. Where they differ from [Bandeja](#bandeja), Bandeja wins.

Private iteration pending the user's checkpoint. Keep Bandeja and the shared
canvas/title alignment. Use the third supplied reference for a spacious list
composition, retaining the product's type, palette and components. Quiet row
boundaries and clear actions carry hierarchy without automatic overview cards.
Document, source, server state and arrival have separate places. Extracted money
is secondary. Use the existing dossier for detail and supported fixes.

Todos keeps successful incoming arrivals accessible. Por revisar, En proceso and
Necesitan atención follow existing server flags and counts. Opening is not resolving;
processing is not financial approval. Ver registro requires a saved linked record;
Resolver requires a supported repair and permission. Preserve keyboard focus,
selected rows and phone layouts. Local loaded-list filtering does not promise a
complete delivery history. Outgoing invoices and customer payment receipts stay
in Facturación, linked to their invoice. A unified delivery log is outside this pilot.

The next row iteration uses shared status pills, 14px primary text and the existing
row-density scale. Amounts remain secondary. Attention reasons sit below document
identity; sender/channel have their own column. Search sits right of the views,
with filtering and view options nearby. Upload is a quiet overflow action.

Archive is Business-wide organization of an incoming entry only. It must preserve
the document, linked record and every financial/review state. Keep unresolved
attention counts and shared audit history intact. Require an editing capability,
persist actor/time in Activity, and provide Archivados/Restaurar. Defer archive
until durable support exists; no local-only substitute, auto-archive or retention
settings. Checkbox selection alone does not change a document's state.

Status tag styling must reuse the actual Registros workflow tag classes and palette:
fully rounded, text-only, 12px medium labels, matching light/dark tones. The older
foundation status pill with an icon and small corner radius is not this convention.
State labels and tone selection still follow incoming-document facts.

### Bandeja current local iteration

These notes are history. Where they differ from [Bandeja](#bandeja), Bandeja wins.

The later user-approved interaction preview supersedes the earlier omission of
selection. Bulk actions change toolbar mode without vertical movement: inline
beside Filtros when there is room, replacing normal controls in the same space
when narrow. No selection banner. Archive/restore is proposed Business-wide;
seen/unseen is personal and separate from extraction. Local interactions are not
proof of durable APIs; technical limits live in the handoff, not product copy.

Canal, Remitente and Estado use draft checkbox multiselects with removable applied
chips. OR within groups, AND between groups. Top state views share that same
filter; multiple states show Vista combinada. Arrival dates reuse the calendar
and default to all dates. Pagination reuses Registros' exact footer, 25/50/100,
with current-page selection and count without navigation when only one page fits.
Bandeja and Registros update on their own, by one rule. In Bandeja a new row
lands at the top; in Registros it lands where the sort puts it. The row carries a
short highlight that fades by itself. The highlight starts when the person can
first see the row, so a row that lands in another view, on another page or off
screen is still marked when reached. Registros is paged by the server, so there
only a row that lands on the page shown is marked; the count and the pages still
update. It is a fuller green wash than a selected
row and has no bar. There is no "new items" bar and no refresh control on either
screen. Nothing the person is doing moves: the first row in view stays where it
is, also at the start of the list and behind an open record, rows already shown
keep their order, and selected rows, an open record and keyboard focus are kept
by record, never by position.
A failed read follows [When a read fails](#when-a-read-fails). A phone keeps the pull gesture. Returning
from detail preserves position.

Narrow Bandeja adapts to a compact list instead of compressing desktop columns.
Use the Registros bordered-list treatment, document identity first, quiet amount,
sender/channel/arrival together, then workflow and the supported next action.
Do not show empty sender dashes on phone. Keep checkboxes distinct from unseen
marks and preserve 44px action targets. Search takes a stable full row when narrow;
icons never wrap independently inside controls.

Bandeja's desktop order is Documento, Canal, Remitente, Monto, Moneda, Estado,
Llegada and the final action. Monto and Moneda are separate columns,
using Registros' exact formatter, amount-width helper, currency width/symbol and
numeric alignment. Both have independent visibility settings; phone keeps the
amount with its currency as secondary information. Filter checkbox groups reuse
Registros Revisión's parent mixed/all/none and search-results selection behavior.

Bulk organization confirms through the shared success toast with Deshacer, not
an inline banner. Undo restores prior values per item, including mixed seen
states. The shared toast timing, keyboard, focus/hover pause, phone
placement and reduced-motion behavior apply. Local undo is not durable API proof.

Bandeja table cells use Registros' 12px left/right padding. Documento reserves
its text width plus the icon slot; Remitente has a protected 240px minimum, and
both receive remaining width. Monto uses the shared adaptive measure and Moneda
retains 80px. Do not squeeze numeric columns to fit long identity text; preserve
minimum widths and use the compact list on narrow canvases.

Bandeja private iteration: one document identity per independently processable
document. A compact Adjunto control opens the original; full filename belongs
in its tooltip/preview. Desktop order: Documento, Adjunto, Canal, Remitente,
Monto, Moneda, Estado, Llegada, action. Keep Monto/Moneda separate and in place.
Do not infer document type from email subject or supplier identity. Delivery
exceptions retain context in detail; do not fabricate files or split pages.

Bandeja standalone text-note refinement: Contenido replaces Documento so files
and notes share one heading. Notes use original opening words, a message icon,
Sin archivo under Adjunto, actual channel/sender/arrival and Ver nota. Full text
belongs in detail. Standalone intake is explicitly preview-only until wired;
never classify every conversation as an inbox note, duplicate captions, infer
follow-up links by timing, invent attachments or create approved expenses.
Monto and Moneda keep their positions and remain unknown without stored values.

Bandeja default list refinement: prioritize Contenido and Estado; cap Remitente
at 240px and allow Estado at least 240px. Normal review readiness is neutral;
exceptions retain the stronger pill. Monto/Moneda are unchecked by default but
retain their order when revealed. No attachment uses a dash. Delivery exceptions
use actual subject/sole filename and keep the reason in Estado. Preserve the
unseen gutter. Optional column reordering is deferred.


Bandeja intake inspection uses the existing dossier shell: original content,
source/sender/arrival context and the specific supported next action. Preserve
verbatim message text and captions; keep originals expanded and unavailable
content retryable. Financial review remains in its established dossier. Return
focus and list position when inspection closes. Adjunto is left-aligned with
enough width for both supported languages.

Bandeja loading rows inherit its grid, density, visible information and compact
phone layout. Use the shared delayed shimmer and reduced-motion treatment;
loading placeholders are not interactive and page selection stays disabled.


Bandeja checkpoint cleared by Lucas on 2026-10-27. The final approved surface and
backend boundaries are consolidated in
`docs/handoffs/reception-design-checkpoint-20261026.md`; this supersedes earlier
Reception iteration descriptions where they conflict. Freeze the design for
integration; preserve connected behavior while adapting the minimal shared diffs.
