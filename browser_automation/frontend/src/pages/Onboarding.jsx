import { useState } from "react";
import axios from "axios";
import { toast } from "sonner";
import { Field, Choice } from "./fields";
import { IndustrySelect, DatePicker } from "./pickers";

const API = `${process.env.REACT_APP_BACKEND_URL}/api`;
const EMPTY = { full_name: "", email: "", phone: "", company: "", industry: "", company_size: "", tier: "", modules: [], kickoff_date: "", notes: "", agreed_terms: false };
const INDUSTRIES = ["Technology", "Finance", "Healthcare", "Retail", "Manufacturing", "Education", "Other"];
const SIZES = ["1-10", "11-50", "51-200", "200+"];
const TIERS = ["Starter", "Scale", "Enterprise"];
const MODULES = ["AI Assistant", "Analytics", "API Webhooks", "SLA Support"];

export default function Onboarding() {
  const [f, setF] = useState(EMPTY);
  const [saving, setSaving] = useState(false);
  const set = (k) => (e) => setF({ ...f, [k]: e.target.type === "checkbox" ? e.target.checked : e.target.value });
  const toggleModule = (m) => setF({ ...f, modules: f.modules.includes(m) ? f.modules.filter((x) => x !== m) : [...f.modules, m] });

  const submit = async (e) => {
    e.preventDefault();
    if (!f.agreed_terms) return toast.error("Please agree to the terms first");
    setSaving(true);
    try {
      await axios.post(`${API}/clients`, f);
      toast.success(`Client ${f.full_name} registered`);
      setF(EMPTY);
    } catch (err) {
      toast.error(err.response?.data?.detail || "Failed to save");
    } finally { setSaving(false); }
  };

  return (
    <form onSubmit={submit} data-testid="onboarding-form" className="space-y-10">
      <div>
        <p className="font-mono text-xs uppercase tracking-[0.25em] text-cyan-400/90">step 01 · client intake</p>
        <h1 className="mt-2 font-display text-4xl font-extrabold tracking-tight text-slate-50">Client Onboarding</h1>
      </div>

      <section className="grid gap-5 sm:grid-cols-2">
        <Field id="full_name" label="Full name" value={f.full_name} onChange={set("full_name")} required testid="input-full-name" />
        <Field id="email" label="Work email" type="email" value={f.email} onChange={set("email")} required testid="input-email" />
        <Field id="phone" label="Phone number" type="tel" value={f.phone} onChange={set("phone")} testid="input-phone" />
        <Field id="company" label="Company name" value={f.company} onChange={set("company")} testid="input-company" />
        <IndustrySelect options={INDUSTRIES} value={f.industry} onChange={(v) => setF({ ...f, industry: v })} />
        <DatePicker value={f.kickoff_date} onChange={(v) => setF({ ...f, kickoff_date: v })} />
      </section>

      <fieldset className="space-y-3">
        <legend className="field-label mb-3">Company size</legend>
        <div className="flex flex-wrap gap-3">
          {SIZES.map((s) => <Choice key={s} type="radio" name="company_size" value={s} label={`${s} employees`} checked={f.company_size === s} onChange={set("company_size")} testid={`radio-size-${s}`} />)}
        </div>
      </fieldset>

      <fieldset className="space-y-3">
        <legend className="field-label mb-3">Subscription tier</legend>
        <div className="grid gap-3 sm:grid-cols-3">
          {TIERS.map((t) => <Choice key={t} type="radio" name="tier" value={t} label={`${t} plan`} checked={f.tier === t} onChange={set("tier")} testid={`radio-tier-${t.toLowerCase()}`} big />)}
        </div>
      </fieldset>

      <fieldset className="space-y-3">
        <legend className="field-label mb-3">Requested modules</legend>
        <div className="flex flex-wrap gap-3">
          {MODULES.map((m) => <Choice key={m} type="checkbox" name="modules" value={m} label={m} checked={f.modules.includes(m)} onChange={() => toggleModule(m)} testid={`checkbox-module-${m.toLowerCase().replace(/\s+/g, "-")}`} />)}
        </div>
      </fieldset>

      <div className="space-y-2">
        <label htmlFor="notes" className="field-label">Special instructions</label>
        <textarea id="notes" data-testid="textarea-notes" rows={4} value={f.notes} onChange={set("notes")} className="field-input resize-none" />
      </div>

      <div className="flex flex-wrap items-center justify-between gap-4 border-t border-white/5 pt-6">
        <Choice type="checkbox" name="agreed_terms" label="I agree to the terms of service" checked={f.agreed_terms} onChange={set("agreed_terms")} testid="checkbox-agree-terms" />
        <div className="flex gap-3">
          <button type="button" data-testid="button-reset-form" onClick={() => setF(EMPTY)} className="rounded-md border border-white/10 px-5 py-2.5 text-sm text-slate-300 transition-colors hover:text-white">Reset form</button>
          <button type="submit" disabled={saving} data-testid="button-submit-client" className="rounded-md bg-indigo-500 px-6 py-2.5 text-sm font-semibold text-white transition-colors hover:bg-indigo-400 disabled:opacity-50">
            {saving ? "Saving…" : "Submit client registration"}
          </button>
        </div>
      </div>
    </form>
  );
}
