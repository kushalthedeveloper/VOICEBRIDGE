import { UserManager, WebStorageStateStore } from "oidc-client-ts";

const authority = (import.meta.env.VITE_OIDC_AUTHORITY || "").trim();
const clientId = (import.meta.env.VITE_OIDC_CLIENT_ID || "").trim();
const basePath = import.meta.env.BASE_URL || "/";
const appBase = basePath.endsWith("/") ? basePath : `${basePath}/`;

export const oidcConfigured = Boolean(authority && clientId);
export const OIDC_ROLE_CLAIM = (import.meta.env.VITE_OIDC_ROLE_CLAIM || "role").trim();

export const authManager = oidcConfigured
  ? new UserManager({
      authority,
      client_id: clientId,
      response_type: "code",
      scope: (import.meta.env.VITE_OIDC_SCOPE || "openid profile").trim(),
      redirect_uri: `${window.location.origin}${appBase}auth/callback`,
      post_logout_redirect_uri: `${window.location.origin}${appBase}`,
      userStore: new WebStorageStateStore({ store: window.sessionStorage }),
      stateStore: new WebStorageStateStore({ store: window.sessionStorage }),
      automaticSilentRenew: false,
      monitorSession: false
    })
  : null;
