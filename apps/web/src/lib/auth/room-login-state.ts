/**
 * State of the situation-room sign-in form, as a pure reducer so the
 * "always start again from email and password" rule can be unit-tested.
 * No "@/" imports: the Node test runner loads this file directly.
 */

export type RoomLoginStep =
  | { kind: "password" }
  /** A temporary password was accepted: choose your own before anything else. */
  | { kind: "new-password"; enrolled: boolean }
  | { kind: "code" }
  | { kind: "enrol"; secret: string; uri: string };

export interface RoomLoginState {
  step: RoomLoginStep;
  email: string;
  password: string;
  /** The new password and its repeat (the new-password step only). */
  newPassword: string;
  confirmPassword: string;
  code: string;
  error: string | null;
  busy: boolean;
}

export type RoomLoginAction =
  | { type: "edit"; field: "email" | "password" | "newPassword" | "confirmPassword" | "code"; value: string }
  | { type: "submitting" }
  | { type: "failed"; message: string; clearCode?: boolean }
  /** A temporary password was accepted: set your own first. */
  | { type: "need-new-password"; enrolled: boolean }
  /** Password accepted and the account already has an authenticator app. */
  | { type: "need-code" }
  /** Password accepted; first sign-in, so set up an authenticator app. */
  | { type: "need-enrol"; secret: string; uri: string }
  /** Back to email and password, keeping the email, with an optional message. */
  | { type: "start-over"; message?: string | null }
  /** Signed in, or the page was left: forget everything. */
  | { type: "reset" };

export const FRESH_ROOM_LOGIN: RoomLoginState = {
  step: { kind: "password" },
  email: "",
  password: "",
  newPassword: "",
  confirmPassword: "",
  code: "",
  error: null,
  busy: false,
};

const FORGET_PASSWORDS = { password: "", newPassword: "", confirmPassword: "" };

export function roomLoginReducer(state: RoomLoginState, action: RoomLoginAction): RoomLoginState {
  switch (action.type) {
    case "edit":
      return { ...state, [action.field]: action.value };
    case "submitting":
      return { ...state, busy: true, error: null };
    case "failed":
      return {
        ...state,
        busy: false,
        error: action.message,
        code: action.clearCode ? "" : state.code,
      };
    case "need-new-password":
      // The temporary password is not needed after this step.
      return {
        ...state,
        ...FORGET_PASSWORDS,
        step: { kind: "new-password", enrolled: action.enrolled },
        code: "",
        busy: false,
      };
    case "need-code":
      // Passwords are not needed after this step, so don't keep them.
      return { ...state, ...FORGET_PASSWORDS, step: { kind: "code" }, code: "", busy: false };
    case "need-enrol":
      return {
        ...state,
        ...FORGET_PASSWORDS,
        step: { kind: "enrol", secret: action.secret, uri: action.uri },
        code: "",
        busy: false,
      };
    case "start-over":
      return { ...FRESH_ROOM_LOGIN, email: state.email, error: action.message ?? null };
    case "reset":
      return FRESH_ROOM_LOGIN;
  }
}
