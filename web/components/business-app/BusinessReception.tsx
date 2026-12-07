"use client";

import {useTranslation} from "react-i18next";
import {useReceivingChannels} from "./business-context";
import {useBusiness} from "./BusinessWorkspace";
import {BusinessEmailAddress} from "./BusinessEmailDeliveries";
import EmailSenders from "./EmailSenders";
import ReceiptReadingControl from "./ReceiptReadingControl";
import {canManageBusiness} from "./business-ui";
import { BUSINESS_SETTING_ROWS } from "./business-settings-navigation";
import {SettingsReadOnly} from "./foundation/SettingsLayout";
import {SURFACE_CARD} from "./foundation/surfaces";
import {CHANNEL_ICON} from "./foundation/channel-icons";

const EmailIcon=CHANNEL_ICON.email;

/**
 * Recepción: how this Business takes documents in. It holds Business facts only: the reading setting, and the
 * receiving email while the server offers it. `flashReading` is another screen sending the person to the switch.
 */
export default function BusinessReception({flashReading}:{flashReading?:number}) {
  const {t}=useTranslation();
  const {chosen}=useBusiness();
  const channels=useReceivingChannels();
  const manages=canManageBusiness(chosen);
  return <div data-testid="business-reception">
    {manages ? null : <SettingsReadOnly/>}
    <ReceiptReadingControl key={chosen?.space_id} variant="inline" flash={flashReading}/>
    {channels.email.available ? <div className="mt-[34px] space-y-6"><section className={SURFACE_CARD} data-setting-row="reception_email">
      <div className="mb-4 flex items-center gap-3"><EmailIcon size={20} className="shrink-0 text-[#56635e] dark:text-white/70" aria-hidden="true"/><h2 className="font-display text-[21px] font-medium text-[#172b26] dark:text-white">{t(BUSINESS_SETTING_ROWS.reception_email.label)}</h2></div>
      <BusinessEmailAddress key={chosen?.space_id}/>
    </section>
    {manages && chosen ? <div className={SURFACE_CARD}><EmailSenders key={chosen.space_id}/></div> : null}</div> : null}
  </div>;
}
