import { joiResolver } from "@hookform/resolvers/joi";
import Joi from "joi";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { useLocation, useNavigate } from "react-router-dom";

import { useAuth } from "../../context/AuthContext.jsx";
import { loginBusiness } from "../../services/authApi.js";
import { getMyTenants } from "../../services/tenantApi.js";
import { AuthPanel } from "./AuthPanel.jsx";
import { getApiErrorMessage } from "../../services/apiError.js";
import { previewReturnPath } from "../../utils/storefrontPaths.js";

const schema = Joi.object({
  email: Joi.string().email({ tlds: false }).required().label("Email"),
  password: Joi.string().required().label("Password"),
});

export function BusinessLogin() {
  const navigate = useNavigate();
  const location = useLocation();
  const { setSession } = useAuth();
  const [serverError, setServerError] = useState("");
  const form = useForm({
    resolver: joiResolver(schema),
    defaultValues: { email: "", password: "" },
  });

  async function goAfterLogin(session) {
    setSession(session);
    if (session.user.mustResetPassword) {
      navigate("/update-password");
      return;
    }
    // Cashiers use this same form. They have no tenant list of their own, so they are
    // sent straight to the counter rather than through the owner dashboard.
    if (session.user.accountType === "cashier") {
      navigate("/cashier");
      return;
    }
    const returnTo = previewReturnPath(location.state?.previewReturnTo);
    if (returnTo && session.user.accountType === "business_owner") {
      navigate(returnTo, { replace: true });
      return;
    }
    if (session.user.globalRole === "platform_admin") {
      navigate("/admin");
      return;
    }
    const tenants = await getMyTenants().catch(() => []);
    navigate(tenants.length ? "/dashboard" : "/dashboard/business?setup=business");
  }

  async function submit(values) {
    setServerError("");
    try {
      const session = await loginBusiness({ email: values.email, password: values.password });
      await goAfterLogin(session);
    } catch (error) {
      const message = getApiErrorMessage(error, "Login failed.");
      if (error?.response?.status === 401 || /invalid credentials/i.test(message)) {
        setServerError("Invalid email or password. Use Forgot password if you need a reset code.");
      } else {
        setServerError(message);
      }
    }
  }

  return (
    <AuthPanel
      title="Sign in to your business"
      subtitle="Owners and cashiers both use this form — you will land in the right workspace."
      mode="login"
      authVariant="password"
      register={form.register}
      errors={form.formState.errors}
      isSubmitting={form.formState.isSubmitting}
      serverError={serverError}
      onSubmit={form.handleSubmit(submit)}
      submitLabel="Sign in"
      switchLabel="New to BizXusAI?"
      switchLinkLabel="Create an account"
      switchTo="/register"
      passwordResetTo="/forgot-password"
    />
  );
}
