import { useState, type FormEvent } from "react";
import {
  decidePluginConnection, listPluginGrants, previewPluginConnection, Refused, requestReason,
  revokePluginGrant,
} from "./client";
import { Field } from "./field";
import { useLoaded } from "./loading";
import { Group } from "./settinggroup";
import { FORMAT_LANGUAGES, useWords, type Say, type Words } from "./words";
import "./plugingroup.css";

type Preview = Awaited<ReturnType<typeof previewPluginConnection>>;

const SCOPE_NAMES: Record<Preview["scopes"][number], Words> = {
  "items:submit": { zh: "将链接添加到你的资料库", en: "Add links to your library" },
  "items:read": { zh: "查看本连接所提交条目的状态、标题和已有概述", en: "Read the status, title and saved overview of items submitted through this connection" },
  "digests:write": { zh: "获取本连接所提交条目的已有概述，缺少时用你的模型生成", en: "Get the saved overview of each item submitted through this connection or use your model to write one" },
};

function refusal(error: unknown, say: Say): string {
  if (error instanceof Refused && error.status === 404) {
    return say({ zh: "找不到这个配对码，或它已过期。请从插件获取新码。", en: "This code was not found or has expired. Request a new code from the plugin." });
  }
  if (error instanceof Refused && error.status === 429) {
    return say({ zh: "尝试次数过多，请稍后重试。", en: "Too many attempts. Try again later." });
  }
  return requestReason(error);
}

export function PluginGroup() {
  const say = useWords();
  const [code, setCode] = useState("");
  const [preview, setPreview] = useState<Preview>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const [message, setMessage] = useState("");
  const [round, setRound] = useState(0);
  const grants = useLoaded(listPluginGrants, String(round));

  async function show(event: FormEvent) {
    event.preventDefault();
    if (busy || !code.trim()) return;
    setBusy(true);
    setError(undefined);
    setMessage("");
    try {
      setPreview(await previewPluginConnection(code.trim()));
    } catch (problem) {
      setError(refusal(problem, say));
    } finally {
      setBusy(false);
    }
  }

  async function decide(approve: boolean) {
    if (busy || !preview) return;
    setBusy(true);
    setError(undefined);
    try {
      await decidePluginConnection(code.trim(), approve);
      setPreview(undefined);
      setCode("");
      setMessage(say(approve
        ? { zh: "已授权，可以回到插件。", en: "Authorised. You can return to the plugin." }
        : { zh: "已拒绝连接。", en: "Connection declined." }));
      setRound((r) => r + 1);
    } catch (problem) {
      setError(refusal(problem, say));
      if (problem instanceof Refused && problem.status === 404) setPreview(undefined);
    } finally {
      setBusy(false);
    }
  }

  async function revoke(id: string) {
    if (busy) return;
    setBusy(true);
    setError(undefined);
    setMessage("");
    try {
      await revokePluginGrant(id);
      setMessage(say({ zh: "已撤销连接。", en: "Connection revoked." }));
      setRound((r) => r + 1);
    } catch (problem) {
      setError(requestReason(problem));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Group heading={say({ zh: "插件连接", en: "Plugin connections" })}
      line={say({ zh: "输入插件给你的配对码，查看它申请的权限。", en: "Enter the code shown by the plugin to review its requested permissions." })}
      refused={undefined}>
      {() => <>
        {preview ? (
          <div className="plugin-review">
            <h4>{preview.name}</h4>
            <p><code>{preview.client_id}</code> · <code>{code}</code></p>
            <ul>{preview.scopes.map((scope) => <li key={scope}>{say(SCOPE_NAMES[scope])}</li>)}</ul>
            <div className="account-actions">
              <button disabled={busy} onClick={() => void decide(true)}>{say({ zh: "允许连接", en: "Allow connection" })}</button>
              <button disabled={busy} onClick={() => void decide(false)}>{say({ zh: "拒绝", en: "Decline" })}</button>
            </div>
          </div>
        ) : (
          <form className="account-form" onSubmit={(event) => void show(event)}>
            <Field label={say({ zh: "配对码", en: "Pairing code" })} value={code} required
              maxLength={20} autoCapitalize="characters" autoComplete="off" spellCheck={false} readOnly={busy}
              onChange={(event) => { setCode(event.target.value); setError(undefined); setMessage(""); }} />
            <div><button disabled={busy || !code.trim()}>{say({ zh: "查看权限", en: "Review permissions" })}</button></div>
          </form>
        )}
        {error && <p role="alert" className="status failed">{error}</p>}
        {message && <p role="status" className="status">{message}</p>}
        <h4 className="setting-subheading plugin-connections-title">{say({ zh: "已授权的连接", en: "Authorised connections" })}</h4>
        {grants.state === "failed" && <p className="status failed" role="alert">{grants.reason}{" "}
          <button onClick={() => setRound((r) => r + 1)}>{say({ zh: "重试", en: "Retry" })}</button></p>}
        {grants.state === "ready" && (grants.value.length === 0
          ? <p className="setting-line">{say({ zh: "暂无连接。", en: "No connections yet." })}</p>
          : <>
            <p className="setting-line">{say({
              zh: "撤销后，插件无法再发起新请求。已经开始的请求仍可能完成并返回结果。",
              en: "Revoking a connection blocks new requests. Requests already in progress may still finish and return results.",
            })}</p>
            <ul className="plugin-connections">{grants.value.map((grant) =>
              <li key={grant.id}>
                <strong>{grant.name}</strong> <code>{grant.client_id}</code>
                <p>{grant.scopes.map((scope) => say(SCOPE_NAMES[scope])).join(say({ zh: "、", en: ", " }))}</p>
                <p>{say({ zh: "授权时间", en: "Authorised on" })}{" "}
                  <time dateTime={grant.created_at}>{new Date(grant.created_at).toLocaleString(say(FORMAT_LANGUAGES))}</time></p>
                <p>{say({ zh: "连接编号", en: "Connection ID" })} <code>{grant.id}</code></p>
                <button disabled={busy} onClick={() => void revoke(grant.id)}>{say({ zh: "撤销连接", en: "Revoke connection" })}</button>
              </li>)}</ul>
          </>)}
      </>}
    </Group>
  );
}
