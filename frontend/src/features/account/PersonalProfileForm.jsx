import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { apiClient } from "../../services/apiClient.js";
import { getApiErrorMessage } from "../../services/apiError.js";
import { resolveUploadUrl } from "../../services/publicWebsiteApi.js";
import { useAuth } from "../../context/AuthContext.jsx";
import { useCustomer } from "../../context/CustomerContext.jsx";

export function ProfileField({ label, ...props }) {
  return <label className="block text-sm font-semibold text-slate-700">{label}
    <input className="mt-2 w-full rounded-xl border border-slate-200 bg-white px-4 py-3 font-normal text-slate-900 focus:border-sky-400 focus:outline-none" {...props} />
  </label>;
}

export function PersonalProfileForm({ customerMode = false }) {
  const auth = useAuth();
  const portal = useCustomer();
  const user = customerMode ? portal.customer : auth.user;
  const refresh = customerMode ? portal.refreshCustomerMe : auth.refreshSession;
  const prefix = customerMode ? "/customer/auth/personal-profile" : "/auth/profile";
  const passwordPrefix = customerMode ? "/customer/auth" : "/auth";
  const [profile, setProfile] = useState({ fullName: "", phone: "" });
  const [email, setEmail] = useState("");
  const [currentPassword, setCurrentPassword] = useState("");
  const [emailPassword, setEmailPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [challenge, setChallenge] = useState(null);
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    setProfile({ fullName: user?.fullName || "", phone: user?.phone || "" });
  }, [user?.id, user?.fullName, user?.phone]);

  async function run(action) {
    setBusy(true); setError(""); setMessage("");
    try { await action(); } catch (err) { setError(getApiErrorMessage(err, "Unable to save your changes.")); }
    finally { setBusy(false); }
  }

  async function acceptSession(session) {
    if (customerMode) portal.setCustomerSession(session);
    else auth.setSession(session);
    await refresh();
  }

  const card = "space-y-4 rounded-2xl border border-sky-100 bg-white p-6 shadow-sm";
  return <section className="space-y-5">
    <div><h1 className="text-2xl font-bold text-slate-900">My Profile</h1><p className="mt-1 text-sm text-slate-500">Manage your personal details and account security.</p></div>
    {error && <p role="alert" className="rounded-xl bg-red-50 p-4 text-red-700">{error}</p>}
    {message && <p role="status" className="rounded-xl bg-emerald-50 p-4 text-emerald-800">{message}</p>}
    <form className={card} onSubmit={(event) => { event.preventDefault(); run(async () => {
      await apiClient.put(prefix, profile); await refresh(); setMessage("Your personal profile has been saved.");
    }); }}>
      <h2 className="font-bold">Personal details</h2>
      <div className="grid gap-4 sm:grid-cols-2">
        <ProfileField label="Full name" required minLength={2} maxLength={120} autoComplete="name" value={profile.fullName} onChange={(e) => setProfile({ ...profile, fullName: e.target.value })} />
        <ProfileField label="Phone" type="tel" maxLength={30} autoComplete="tel" value={profile.phone} onChange={(e) => setProfile({ ...profile, phone: e.target.value })} />
      </div>
      <p className="text-xs text-slate-500">Changing your phone clears its verification. Your current email is {user?.email || "not set"}.</p>
      <button className="ui-btn-primary" disabled={busy}>Save profile</button>
    </form>
    <div className={card}>
      <h2 className="font-bold">Profile photo</h2>
      {user?.profilePhoto?.url && <img src={resolveUploadUrl(user.profilePhoto.url)} alt="Your profile" className="h-20 w-20 rounded-full object-cover" />}
      <label className="block text-sm">Choose a photo (JPG, PNG, WEBP or GIF, up to 5MB)
        <input className="mt-3 block max-w-full" type="file" accept="image/jpeg,image/png,image/webp,image/gif" disabled={busy} onChange={(event) => {
          const file = event.target.files?.[0]; event.target.value = "";
          if (!file) return;
          run(async () => {
            if (file.size > 5 * 1024 * 1024) throw new Error("Choose an image of 5MB or smaller.");
            const data = new FormData(); data.append("file", file);
            await apiClient.post(prefix + "/photo", data, { headers: { "Content-Type": "multipart/form-data" } });
            await refresh(); setMessage("Your profile photo has been updated.");
          });
        }} />
      </label>
    </div>
    <form className={card} onSubmit={(event) => { event.preventDefault(); run(async () => {
      const response = await apiClient.post(prefix + "/email/request", { email, currentPassword: emailPassword });
      setChallenge(response.data.data); setCode(""); setEmailPassword(""); setMessage(response.data.data.message);
    }); }}>
      <h2 className="font-bold">Change email</h2>
      <p className="text-sm text-slate-500">Your current email remains active until you verify the new address. Other sessions end after verification.</p>
      <ProfileField label="New email" type="email" required autoComplete="email" value={email} onChange={(e) => { setEmail(e.target.value); setChallenge(null); }} />
      <ProfileField label="Current password" type="password" required autoComplete="current-password" value={emailPassword} onChange={(e) => setEmailPassword(e.target.value)} />
      <button className="ui-btn-secondary" disabled={busy}>Send verification code</button>
    </form>
    {challenge && <form className={card} onSubmit={(event) => { event.preventDefault(); run(async () => {
      const response = await apiClient.post(prefix + "/email/confirm", { challengeId: challenge.challengeId, code });
      await acceptSession(response.data.data); setChallenge(null); setCode(""); setEmail(""); setMessage("Your new email is verified and active.");
    }); }}>
      <p className="text-sm">Verify {challenge.email}. {challenge.demoDelivery ? "Demo delivery is enabled; no real email was sent." : "Check your new email for the six-digit code."}</p>
      <ProfileField label="Verification code" required inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" maxLength={6} value={code} onChange={(e) => setCode(e.target.value)} />
      <button className="ui-btn-primary" disabled={busy}>Verify and change email</button>
    </form>}
    <form className={card} onSubmit={(event) => { event.preventDefault(); run(async () => {
      if (newPassword !== confirmPassword) { setError("New passwords do not match."); return; }
      const response = await apiClient.post(passwordPrefix + "/password/change", { currentPassword, newPassword });
      await acceptSession(response.data.data); setCurrentPassword(""); setNewPassword(""); setConfirmPassword(""); setMessage("Password changed. Other sessions have been signed out.");
    }); }}>
      <h2 className="font-bold">Change password</h2>
      <ProfileField label="Current password" type="password" required autoComplete="current-password" value={currentPassword} onChange={(e) => setCurrentPassword(e.target.value)} />
      <ProfileField label="New password" type="password" required autoComplete="new-password" value={newPassword} onChange={(e) => setNewPassword(e.target.value)} />
      <ProfileField label="Confirm new password" type="password" required autoComplete="new-password" value={confirmPassword} onChange={(e) => setConfirmPassword(e.target.value)} />
      <p className="text-xs text-slate-500">Use at least 8 characters with uppercase, lowercase, a number and a symbol. Avoid your name, email and phone.</p>
      <button className="ui-btn-primary" disabled={busy}>Change password</button>
      <Link className="ml-4 text-sm text-sky-700 underline" to={customerMode ? "/customer/forgot-password" : "/forgot-password"}>Forgot password?</Link>
    </form>
  </section>;
}

export function PersonalProfilePage() {
  return <div className="mx-auto max-w-3xl"><PersonalProfileForm /></div>;
}
