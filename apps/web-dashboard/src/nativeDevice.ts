import { Capacitor } from "@capacitor/core";
import { Device } from "@capacitor/device";
import { SecureStoragePlugin } from "capacitor-secure-storage-plugin";

const TOKEN_KEY = "voicebridge.device_token";
const DEVICE_ID_KEY = "voicebridge.device_id";
const CAPABILITIES_KEY = "voicebridge.device_capabilities";

function assertNativeSecureStorage() {
  if (!Capacitor.isNativePlatform()) {
    throw new Error("Device credentials may only be stored by the native Android/iOS secure-storage provider.");
  }
}

function normalizedApiBase(apiBase: string): string {
  const base = apiBase.trim().replace(/\/+$/, "");
  if (!base) throw new Error("Set VITE_API_URL to the HTTPS API address reachable from this phone.");
  let parsed: URL;
  try { parsed = new URL(base); } catch { throw new Error("The API URL is invalid."); }
  const loopback = ["localhost", "127.0.0.1", "::1"].includes(parsed.hostname);
  if (parsed.protocol !== "https:" && !(loopback && parsed.protocol === "http:")) {
    throw new Error("Phone pairing requires HTTPS except for local loopback development.");
  }
  return base;
}

export async function hasNativeDeviceCredential(): Promise<boolean> {
  assertNativeSecureStorage();
  try {
    const result = await SecureStoragePlugin.get({ key: TOKEN_KEY });
    return Boolean(result.value);
  } catch {
    return false;
  }
}

export async function pairNativeDevice(apiBase: string, pairingCode: string, name: string, platform: string) {
  assertNativeSecureStorage();
  const base = normalizedApiBase(apiBase);
  if (pairingCode.length < 20) throw new Error("Enter the full one-time pairing code.");
  const response = await fetch(`${base}/v1/devices/claim`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      pairing_code: pairingCode,
      name,
      platform,
      capabilities: ["device.status.read", "battery.status.read"]
    })
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `Pairing failed (${response.status}).`);
  if (typeof body.device_token !== "string" || typeof body.device?.device_id !== "string") {
    throw new Error("The API returned an incomplete pairing response. Ask an administrator to revoke the incomplete device record.");
  }
  // Persist the bearer token only in Android Keystore / iOS Keychain.
  // The plugin's web fallback is never called by this module.
  try {
    await SecureStoragePlugin.set({ key: TOKEN_KEY, value: body.device_token });
    await SecureStoragePlugin.set({ key: DEVICE_ID_KEY, value: body.device.device_id });
    await SecureStoragePlugin.set({ key: CAPABILITIES_KEY, value: JSON.stringify(body.device.capabilities || []) });
  } catch {
    await SecureStoragePlugin.remove({ key: TOKEN_KEY }).catch(() => undefined);
    await SecureStoragePlugin.remove({ key: DEVICE_ID_KEY }).catch(() => undefined);
    await SecureStoragePlugin.remove({ key: CAPABILITIES_KEY }).catch(() => undefined);
    throw new Error(`The server paired this phone, but native secure storage failed. Ask an administrator to revoke device ${body.device.device_id} before retrying.`);
  }
  return body.device as { device_id: string; name: string };
}

export async function sendNativeDeviceHeartbeat(apiBase: string): Promise<void> {
  assertNativeSecureStorage();
  const base = normalizedApiBase(apiBase);
  const stored = await SecureStoragePlugin.get({ key: TOKEN_KEY });
  if (!stored.value) throw new Error("This phone has no stored pairing credential.");

  // Read battery information only after the user explicitly taps the heartbeat button.
  // Older pairings without this capability continue sending a basic heartbeat.
  const capabilityRecord = await SecureStoragePlugin.get({ key: CAPABILITIES_KEY }).catch(() => ({ value: "[]" }));
  let batteryStatus: { level_percent: number; is_charging: boolean } | undefined;
  try {
    const capabilities = JSON.parse(capabilityRecord.value || "[]") as string[];
    if (!capabilities.includes("battery.status.read")) throw new Error("battery capability not enrolled");
    const battery = await Device.getBatteryInfo();
    if (typeof battery.batteryLevel === "number" && Number.isFinite(battery.batteryLevel) && typeof battery.isCharging === "boolean") {
      batteryStatus = {
        level_percent: Math.max(0, Math.min(100, Math.round(battery.batteryLevel * 100))),
        is_charging: battery.isCharging
      };
    }
  } catch {
    // Battery reporting is optional; the basic device heartbeat remains useful.
  }

  const response = await fetch(`${base}/v1/devices/heartbeat`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${stored.value}`
    },
    body: JSON.stringify({
      state: "online",
      ...(batteryStatus ? { battery_status: batteryStatus } : {})
    })
  });
  const body = await response.json().catch(() => ({}));
  if (response.status === 401 || response.status === 403) {
    throw new Error(body.detail || "The phone credential is invalid, revoked, or missing the required capability.");
  }
  if (!response.ok) throw new Error(body.detail || `Heartbeat failed (${response.status}).`);
}
