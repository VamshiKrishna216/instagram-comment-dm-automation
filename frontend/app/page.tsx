"use client";

import { FormEvent, useEffect, useState } from "react";

const API = (process.env.NEXT_PUBLIC_API_URL ?? "").replace(/\/$/, "");
type Account = { id: string; username: string; expires_at: string | null; status: string };
type Campaign = {
  account_id: string; media_id: string; name: string; keywords: string[];
  message: string; link: string; disclosure: string; active: boolean;
};
type Delivery = {
  account_id: string; comment_id: string; media_id: string; status: string;
  detail: string | null; attempts: number; received_at: string;
};
type Dashboard = {
  accounts: Account[]; campaigns: Campaign[]; recent: Delivery[];
  analytics: { account_id: string; status: string; total: number }[];
};
type ReelPage = { items: { id: string; caption?: string }[]; after: string | null };
type Section = "Overview" | "Accounts" | "Campaigns" | "DM logs";
const sections: Section[] = ["Overview", "Accounts", "Campaigns", "DM logs"];

class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

async function api<T>(path: string, method = "GET", data?: unknown): Promise<T> {
  const response = await fetch(API + path, {
    method, credentials: "include", cache: "no-store",
    headers: method === "GET" ? {} : { "Content-Type": "application/json", "X-InstaFlow": "1" },
    body: data === undefined ? undefined : JSON.stringify(data)
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new ApiError(response.status, typeof body.detail === "string" ? body.detail : "Request failed.");
  }
  return response.status === 204 ? undefined as T : response.json();
}

const label = (status: string) => status.replaceAll("_", " ");
const timestamp = (date: string) => new Date(date).toLocaleString();

function CampaignEditor({ accounts, campaign, onCancel, onSave }: {
  accounts: Account[]; campaign: Campaign | null; onCancel: () => void;
  onSave: (item: Campaign) => Promise<void>;
}) {
  const [account, setAccount] = useState(campaign?.account_id ?? accounts.find(a => a.status === "connected")?.id ?? "");
  const [media, setMedia] = useState(campaign?.media_id ?? "");
  const [reels, setReels] = useState<ReelPage>({ items: [], after: null });
  const [reelNotice, setReelNotice] = useState("");
  const [loadingReels, setLoadingReels] = useState(false);
  const [saving, setSaving] = useState(false);

  async function loadReels(after?: string) {
    setLoadingReels(true);
    setReelNotice("");
    try {
      const query = after ? "?after=" + encodeURIComponent(after) : "";
      const page = await api<ReelPage>(`/api/accounts/${account}/reels${query}`);
      setReels(previous => ({ items: after ? [...previous.items, ...page.items] : page.items, after: page.after }));
      if (!page.items.length) setReelNotice(page.after ? "No reels on this page. Load more to continue." : "No reels found.");
    } catch (error) {
      setReelNotice(error instanceof Error ? error.message : "Could not load reels.");
    } finally {
      setLoadingReels(false);
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const value = (key: string) => String(form.get(key) ?? "").trim();
    setSaving(true);
    try {
      await onSave({
        account_id: account, media_id: media.trim(), name: value("name"),
        keywords: value("keywords").split(",").map(x => x.trim()).filter(Boolean),
        message: value("message"), link: value("link"), disclosure: value("disclosure"),
        active: form.has("active")
      });
    } finally {
      setSaving(false);
    }
  }

  return <form className="panel editor" onSubmit={submit}>
    <h3>{campaign ? "Edit campaign" : "New campaign"}</h3>
    <div className="fields">
      <label>Instagram account<select required value={account} disabled={!!campaign || loadingReels}
        onChange={e => { setAccount(e.target.value); setReels({ items: [], after: null }); setReelNotice(""); setMedia(""); }}>
        <option value="">Select an account</option>
        {accounts.filter(item => item.status === "connected" || item.id === account)
          .map(item => <option key={item.id} value={item.id}>@{item.username}</option>)}
      </select></label>
      <label>Reel ID<input required disabled={!!campaign} inputMode="numeric" pattern="[0-9]{1,32}" value={media}
        onChange={e => setMedia(e.target.value)} /></label>
    </div>
    {!campaign && <div className="actions">
      <button type="button" disabled={!account || loadingReels} onClick={() => void loadReels()}>Browse reels</button>
      {!!reels.items.length && <select aria-label="Select a reel" value={media} onChange={e => setMedia(e.target.value)}>
        <option value="">Select a reel</option>
        {reels.items.map(reel => <option key={reel.id} value={reel.id}>{reel.caption?.slice(0, 80) || reel.id}</option>)}
      </select>}
      {reels.after && <button type="button" disabled={loadingReels} onClick={() => void loadReels(reels.after!)}>Load more</button>}
      {reelNotice && <span role="status">{reelNotice}</span>}
    </div>}
    <label>Campaign name<input name="name" required maxLength={80} defaultValue={campaign?.name} /></label>
    <label>Keywords, separated by commas<input name="keywords" required maxLength={1620} defaultValue={campaign?.keywords.join(", ")} placeholder="guide, send me the link" /></label>
    <label>Private reply<textarea name="message" required maxLength={400} defaultValue={campaign?.message} /></label>
    <div className="fields">
      <label>Affiliate URL<input type="url" name="link" required maxLength={400} defaultValue={campaign?.link} placeholder="https://" /></label>
      <label>Affiliate disclosure<input name="disclosure" required maxLength={180} defaultValue={campaign?.disclosure} placeholder="I may earn a commission from this link." /></label>
    </div>
    <label className="check"><input type="checkbox" name="active" defaultChecked={campaign?.active ?? false} /> Active</label>
    <div className="actions"><button className="primary" disabled={saving}>{saving ? "Saving…" : "Save campaign"}</button>
      <button type="button" onClick={onCancel} disabled={saving}>Cancel</button></div>
  </form>;
}

export default function Home() {
  const [data, setData] = useState<Dashboard | null>(null);
  const [section, setSection] = useState<Section>("Overview");
  const [accountFilter, setAccountFilter] = useState("");
  const [loading, setLoading] = useState(true);
  const [signedOut, setSignedOut] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [editor, setEditor] = useState<{ campaign: Campaign | null } | null>(null);

  async function refresh() {
    try {
      setData(await api<Dashboard>("/api/dashboard"));
      setSignedOut(false);
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        setSignedOut(true);
        setData(null);
        return;
      }
      throw error;
    } finally {
      setLoading(false);
    }
  }

  async function act(task: () => Promise<void>) {
    setBusy(true);
    setNotice("");
    try { await task(); }
    catch (error) { setNotice(error instanceof Error ? error.message : "Request failed."); }
    finally { setBusy(false); }
  }

  useEffect(() => {
    const url = new URL(window.location.href);
    const result = url.searchParams.get("instagram");
    if (result) {
      setSection("Accounts");
      setNotice(result === "connected" ? "Instagram account connected." :
        result === "meta_error" ? "Instagram could not complete the connection. Check the app settings and try again."
          : "Instagram authorization was denied or expired.");
      url.searchParams.delete("instagram");
      window.history.replaceState(null, "", url);
    }
    refresh().catch(error => setNotice(error.message));
  }, []);

  const accountName = (id: string) => data?.accounts.find(item => item.id === id)?.username ?? id;

  return <main className="shell">
    <header className="header">
      <div className="branding"><span className="logo" aria-hidden="true">↗</span><h1>GVK InstaFlow</h1></div>
      {data && <div className="actions">
        <button disabled={busy} onClick={() => void act(refresh)}>Refresh</button>
        <button disabled={busy} onClick={() => void act(async () => {
          await api("/api/logout", "POST"); setEditor(null); setAccountFilter(""); await refresh();
        })}>Sign out</button>
      </div>}
    </header>
    {notice && <p className="notice" role="status">{notice}</p>}
    {loading && <p role="status">Loading dashboard…</p>}
    {signedOut && <form className="panel signin" onSubmit={event => {
      event.preventDefault();
      const form = event.currentTarget;
      const password = new FormData(form).get("password");
      void act(async () => { await api("/api/login", "POST", { password }); form.reset(); await refresh(); });
    }}>
      <h2>Admin sign in</h2>
      <label>Password<input name="password" type="password" autoComplete="current-password" required maxLength={512} /></label>
      <button className="primary" disabled={busy}>Sign in</button>
    </form>}
    {!loading && !data && !signedOut && <button onClick={() => void act(refresh)}>Retry</button>}
    {data && <>
      <nav aria-label="Dashboard sections">
        {sections.map(item => <button key={item} aria-current={item === section ? "page" : undefined}
          onClick={() => { setSection(item); setEditor(null); }}>{item}</button>)}
      </nav>
      {section === "Overview" && <section>
        <div className="sectionHead"><div><h2>Overview</h2><p>Activity across your Instagram accounts.</p></div></div>
        <div className="cards">
          {[
            ["Connected accounts", data.accounts.filter(account => account.status === "connected").length],
            ["Active campaigns", data.campaigns.filter(campaign => campaign.active).length],
            ["Private replies sent · 30 days", data.analytics.filter(row => row.status === "sent").reduce((sum, row) => sum + row.total, 0)]
          ].map(([title, count]) => <article className="panel metric" key={title}><span>{title}</span><strong>{count}</strong></article>)}
        </div>
        <div className="panel"><h3>Delivery by account · Last 30 days</h3>
          {data.analytics.length ? <div className="table"><table><thead><tr><th>Account</th><th>Status</th><th>Comments</th></tr></thead>
            <tbody>{[...data.analytics].sort((a, b) => a.account_id.localeCompare(b.account_id) || a.status.localeCompare(b.status))
              .map(row => <tr key={row.account_id + row.status}><td>@{accountName(row.account_id)}</td><td><span className="status">{label(row.status)}</span></td><td>{row.total}</td></tr>)}</tbody>
          </table></div> : <p>No comment activity yet.</p>}
        </div>
      </section>}
      {section === "Accounts" && <section>
        <div className="sectionHead"><div><h2>Accounts</h2><p>Connect Instagram business and creator accounts.</p></div>
          <button className="primary" disabled={busy} onClick={() => void act(async () => {
            const { url } = await api<{url: string}>("/api/accounts/connect", "POST");
            window.location.assign(url);
          })}>Connect Instagram</button>
        </div>
        <div className="panel">{data.accounts.length ? <div className="table"><table><thead>
          <tr><th>Account</th><th>Status</th><th>Token expiry</th><th>Actions</th></tr></thead>
          <tbody>{data.accounts.map(account => <tr key={account.id}>
            <td>@{account.username}<small>{account.id}</small></td><td><span className="status">{label(account.status)}</span></td>
            <td>{account.status === "disconnected" ? "—" : account.expires_at ? timestamp(account.expires_at) : "No expiry set"}</td>
            <td>{account.status !== "disconnected" && <button disabled={busy} onClick={() => {
              if (window.confirm(`Disconnect @${account.username} and discard pending replies?`)) {
                void act(async () => { await api(`/api/accounts/${account.id}/disconnect`, "POST"); await refresh(); });
              }
            }}>Disconnect</button>}</td>
          </tr>)}</tbody>
        </table></div> : <p>No connected accounts. Use Connect Instagram to get started.</p>}</div>
      </section>}
      {section === "Campaigns" && <section>
        <div className="sectionHead"><div><h2>Campaigns</h2><p>Send a private reply when a comment matches a keyword on a configured reel.</p></div>
          <button className="primary" disabled={busy || !data.accounts.some(account => account.status === "connected")}
            onClick={() => setEditor({ campaign: null })}>New campaign</button>
        </div>
        {editor && <CampaignEditor key={editor.campaign ? editor.campaign.account_id + editor.campaign.media_id : "new"}
          accounts={data.accounts} campaign={editor.campaign} onCancel={() => setEditor(null)} onSave={item => act(async () => {
            const { account_id, media_id, ...value } = item;
            await api(`/api/accounts/${account_id}/campaigns/${media_id}`, "PUT", value);
            setEditor(null); await refresh(); setNotice("Campaign saved.");
          })} />}
        <div className="panel">{data.campaigns.length ? <div className="table"><table><thead>
          <tr><th>Campaign</th><th>Account</th><th>Keywords</th><th>Status</th><th>Actions</th></tr></thead>
          <tbody>{data.campaigns.map(campaign => <tr key={campaign.account_id + ":" + campaign.media_id}>
            <td>{campaign.name}<small>Reel {campaign.media_id}</small></td><td>@{accountName(campaign.account_id)}</td>
            <td>{campaign.keywords.join(", ")}</td><td><span className="status">{campaign.active ? "Active" : "Paused"}</span></td>
            <td><button disabled={busy} onClick={() => setEditor({ campaign })}>Edit</button></td>
          </tr>)}</tbody>
        </table></div> : <p>No campaigns yet.</p>}</div>
      </section>}
      {section === "DM logs" && <section>
        <div className="sectionHead"><div><h2>DM logs</h2><p>Delivery results for the latest 100 comment events.</p></div>
          <label>Filter by account<select value={accountFilter} onChange={e => setAccountFilter(e.target.value)}>
            <option value="">All accounts</option>{data.accounts.map(item => <option key={item.id} value={item.id}>@{item.username}</option>)}
          </select></label>
        </div>
        <div className="panel"><div className="table"><table><thead>
          <tr><th>Received</th><th>Account</th><th>Comment ID</th><th>Result</th><th>Attempts</th></tr>
        </thead><tbody>{data.recent.filter(row => !accountFilter || row.account_id === accountFilter).map(row =>
          <tr key={row.account_id + ":" + row.comment_id}><td>{timestamp(row.received_at)}</td>
            <td>@{accountName(row.account_id)}</td><td>{row.comment_id}</td><td><span className="status">{label(row.status)}</span>
              {row.detail && <small>{label(row.detail)}</small>}</td><td>{row.attempts}</td></tr>
        )}</tbody></table></div>
        {!data.recent.some(row => !accountFilter || row.account_id === accountFilter) && <p>No recorded events for this selection.</p>}</div>
      </section>}
    </>}
  </main>;
}
