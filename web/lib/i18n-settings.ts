import type { InitOptions } from 'i18next';
import { dgiiChoiceLabel } from './dgii-labels';

/** How the app writes its words. A translator with these settings also uses `dgiiChoiceLabel`. */
export const wordSettings = {
  postProcess: dgiiChoiceLabel.name,
  postProcessPassResolved: true,
  interpolation: {
    escapeValue: false,
  },
  // Missing keys resolve to "" (falsy), also with a `defaultValue`, so `t(dynamicKey) || t(fallback)`
  // actually falls back instead of rendering the raw key.
  parseMissingKeyHandler: () => '',
} satisfies InitOptions;
