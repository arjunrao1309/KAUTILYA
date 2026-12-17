import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  ArrowLeft,
  ArrowRight,
  Check,
  CheckCircle2,
  CircleAlert,
  Fingerprint,
  LockKeyhole,
  ShieldCheck,
} from "lucide-react";
import { useSession } from "@/auth/SessionContext";

const API = "/api/v1";

type Citizen = {
  id: string;
  email: string;
  full_name: string;
  phone: string | null;
  status: string;
  created_at: string;
};

type VerificationRecord = {
  id: string;
  check_type: string;
  provider: string;
  status: string;
  id_last4: string | null;
  attempts: number;
};

type StartIdentityResponse = {
  verification: VerificationRecord;
  mock_otp: string | null;
  message: string;
};

type VerificationStatus = {
  citizen_id: string;
  citizen_status: string;
  identity: VerificationRecord | null;
  background: VerificationRecord | null;
  can_submit_reports: boolean;
};

async function apiRequest<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  let response: Response;

  try {
    response = await fetch(`${API}${path}`, {
      ...options,
      credentials: "include",
      headers: {
        "Content-Type": "application/json",
        ...options.headers,
      },
    });
  } catch (error) {
    if (error instanceof TypeError) {
      throw new Error(
        `Cannot connect to the KAUTILYA backend (${API}${path}). ` +
        "Check that FastAPI is running on http://127.0.0.1:8000 and that the Vite API proxy is active."
      );
    }

    throw error;
  }

  const raw = await response.text();
  let data: any = null;

  try {
    data = raw ? JSON.parse(raw) : null;
  } catch {
    data = null;
  }

  if (!response.ok) {
    const detail = data?.detail;

    if (typeof detail === "string") {
      throw new Error(`HTTP ${response.status}: ${detail}`);
    }

    if (Array.isArray(detail)) {
      const messages = detail
        .map((item: { loc?: string[]; msg?: string }) => {
          const location = item.loc?.slice(1).join(".");
          return location
            ? `${location}: ${item.msg}`
            : item.msg;
        })
        .filter(Boolean);

      throw new Error(
        `HTTP ${response.status}: ${messages.join(" | ")}`
      );
    }

    if (typeof data?.message === "string") {
      throw new Error(`HTTP ${response.status}: ${data.message}`);
    }

    throw new Error(
      `HTTP ${response.status}: ${raw || response.statusText || "Request failed."}`
    );
  }

  return data as T;
}

const fieldClass =
  "mt-2 block w-full rounded-sm border border-zinc-300 bg-white px-4 py-3.5 text-[14px] text-zinc-900 outline-none transition placeholder:text-zinc-400 focus:border-zinc-900 focus:ring-2 focus:ring-zinc-900/5";

const labelClass =
  "text-[11px] font-semibold uppercase tracking-[0.12em] text-zinc-600";

function Progress({ step }: { step: number }) {
  const labels = ["Account", "Identity", "Confirmation"];

  return (
    <div className="mb-10">
      <div className="flex items-center">
        {labels.map((label, index) => {
          const number = index + 1;
          const complete = step > number;
          const active = step === number;

          return (
            <div key={label} className="flex flex-1 items-center last:flex-none">
              <div className="flex items-center gap-2.5">
                <span
                  className={`flex h-7 w-7 items-center justify-center rounded-full text-[11px] font-semibold ${
                    complete
                      ? "bg-zinc-900 text-white"
                      : active
                        ? "border border-zinc-900 bg-white text-zinc-900"
                        : "border border-zinc-200 text-zinc-400"
                  }`}
                >
                  {complete ? <Check size={13} /> : number}
                </span>
                <span
                  className={`hidden text-xs sm:block ${
                    active ? "font-semibold text-zinc-900" : "text-zinc-400"
                  }`}
                >
                  {label}
                </span>
              </div>

              {index < labels.length - 1 && (
                <div className="mx-3 h-px flex-1 bg-zinc-200" />
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

function Field({
  label,
  value,
  onChange,
  placeholder,
  type = "text",
  autoComplete,
  required = true,
  maxLength,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  placeholder: string;
  type?: string;
  autoComplete?: string;
  required?: boolean;
  maxLength?: number;
}) {
  return (
    <label className="block">
      <span className={labelClass}>{label}</span>
      <input
        className={fieldClass}
        type={type}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        placeholder={placeholder}
        autoComplete={autoComplete}
        required={required}
        maxLength={maxLength}
      />
    </label>
  );
}

export default function RegisterPage() {
  const navigate = useNavigate();
  const { citizen: sessionCitizen, refresh } = useSession();

  const [step, setStep] = useState(1);

  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [phone, setPhone] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [acceptTerms, setAcceptTerms] = useState(false);

  const [citizen, setCitizen] = useState<Citizen | null>(null);

  const [identityNumber, setIdentityNumber] = useState("");
  const [otp, setOtp] = useState("");
  const [mockOtp, setMockOtp] = useState<string | null>(null);

  const [verification, setVerification] =
    useState<VerificationStatus | null>(null);

  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  // A signed-in citizen who returns to finish verification skips account creation
  // and resumes at the identity step — the account already exists.
  useEffect(() => {
    if (sessionCitizen) {
      setCitizen(sessionCitizen);
      setStep((current) => (current === 1 ? 2 : current));
    }
  }, [sessionCitizen]);

  async function register(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");

    if (password !== confirmPassword) {
      setError("The passwords do not match.");
      return;
    }

    if (password.length < 10) {
      setError("Your password must contain at least 10 characters.");
      return;
    }

    if (!acceptTerms) {
      setError("Please accept the terms to continue.");
      return;
    }

    setLoading(true);

    try {
      const result = await apiRequest<Citizen>("/auth/register", {
        method: "POST",
        body: JSON.stringify({
          full_name: fullName.trim(),
          email: email.trim(),
          phone: phone.trim() || null,
          password,
          accept_terms: true,
        }),
      });

      setCitizen(result);
      setStep(2);
      await refresh();
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Registration failed."
      );
    } finally {
      setLoading(false);
    }
  }

  async function startIdentity(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");

    if (!/^[2-9][0-9]{11}$/.test(identityNumber)) {
      setError("Enter a valid 12-digit synthetic test identifier.");
      return;
    }

    setLoading(true);

    try {
      const result = await apiRequest<StartIdentityResponse>(
        "/verification/identity/start",
        {
          method: "POST",
          body: JSON.stringify({ id_number: identityNumber }),
        }
      );

      setMockOtp(result.mock_otp);
      setStep(3);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Identity check could not start."
      );
    } finally {
      setLoading(false);
    }
  }

  async function confirmIdentity(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");

    if (!/^[0-9]{6}$/.test(otp)) {
      setError("Enter the six-digit verification code.");
      return;
    }

    setLoading(true);

    try {
      const result = await apiRequest<VerificationRecord>(
        "/verification/identity/confirm",
        {
          method: "POST",
          body: JSON.stringify({ otp }),
        }
      );

      if (result.status !== "passed") {
        throw new Error("Identity verification has not passed.");
      }

      const current = await apiRequest<VerificationStatus>(
        "/verification/status"
      );

      setVerification(current);
      setStep(4);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Identity verification failed."
      );
    } finally {
      setLoading(false);
    }
  }

  async function runBackgroundCheck() {
    setError("");
    setLoading(true);

    try {
      const result = await apiRequest<VerificationStatus>(
        "/verification/background/run",
        { method: "POST" }
      );

      setVerification(result);
      setStep(5);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Background check failed."
      );
    } finally {
      setLoading(false);
    }
  }

  return (
    <main className="min-h-screen bg-[#f7f7f5] px-5 py-8 sm:px-8 sm:py-12">
      <div className="mx-auto max-w-[520px]">

        <div className="mb-9 flex items-center justify-between">
          <Link
            to="/"
            className="inline-flex items-center gap-2 text-xs text-zinc-500 transition hover:text-zinc-950"
          >
            <ArrowLeft size={15} />
            Back
          </Link>

          <div className="flex items-center gap-2 text-xs text-zinc-500">
            <LockKeyhole size={13} />
            Secure connection
          </div>
        </div>

        <div className="rounded-sm border border-zinc-200 bg-white px-6 py-8 shadow-[0_8px_35px_rgba(0,0,0,0.035)] sm:px-10 sm:py-10">

          <Progress step={step > 3 ? 3 : step} />

          {error && (
            <div
              role="alert"
              className="mb-7 flex items-start gap-3 border border-red-200 bg-red-50 p-4 text-sm leading-6 text-red-800"
            >
              <CircleAlert size={17} className="mt-0.5 shrink-0" />
              <span>{error}</span>
            </div>
          )}

          {step === 1 && (
            <>
              <div className="mb-8">
                <h1 className="text-[30px] font-semibold tracking-tight text-zinc-950">
                  Create your account
                </h1>
                <p className="mt-2 text-sm leading-6 text-zinc-500">
                  Enter your personal details to get started.
                </p>
              </div>

              <form onSubmit={register} className="space-y-5">
                <Field
                  label="Full legal name"
                  value={fullName}
                  onChange={setFullName}
                  placeholder="As shown on your identity document"
                  autoComplete="name"
                />

                <Field
                  label="Email address"
                  value={email}
                  onChange={setEmail}
                  placeholder="name@example.com"
                  type="email"
                  autoComplete="email"
                />

                <Field
                  label="Mobile number"
                  value={phone}
                  onChange={setPhone}
                  placeholder="+91"
                  type="tel"
                  autoComplete="tel"
                />

                <Field
                  label="Password"
                  value={password}
                  onChange={setPassword}
                  placeholder="At least 10 characters"
                  type="password"
                  autoComplete="new-password"
                />

                <Field
                  label="Confirm password"
                  value={confirmPassword}
                  onChange={setConfirmPassword}
                  placeholder="Enter your password again"
                  type="password"
                  autoComplete="new-password"
                />

                <label className="flex cursor-pointer items-start gap-3 pt-1">
                  <input
                    type="checkbox"
                    checked={acceptTerms}
                    onChange={(event) => setAcceptTerms(event.target.checked)}
                    className="mt-1 h-4 w-4 accent-zinc-900"
                  />
                  <span className="text-xs leading-5 text-zinc-500">
                    I agree to the terms and consent to the processing of
                    my information for registration and verification.
                  </span>
                </label>

                <button
                  type="submit"
                  disabled={loading}
                  className="flex w-full items-center justify-center gap-2 rounded-sm bg-zinc-950 px-5 py-4 text-sm font-medium text-white transition hover:bg-zinc-800 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {loading ? "Creating account..." : "Create account"}
                  {!loading && <ArrowRight size={16} />}
                </button>
              </form>

              <p className="mt-7 text-center text-sm text-zinc-500">
                Already have an account?{" "}
                <Link
                  to="/login"
                  className="font-semibold text-zinc-900 underline underline-offset-4"
                >
                  Sign in
                </Link>
              </p>
            </>
          )}

          {step === 2 && (
            <>
              <div className="mb-8">
                <div className="mb-5 flex h-11 w-11 items-center justify-center rounded-full bg-zinc-100">
                  <Fingerprint size={22} className="text-zinc-800" />
                </div>

                <h1 className="text-[30px] font-semibold tracking-tight text-zinc-950">
                  Verify your identity
                </h1>
                <p className="mt-2 text-sm leading-6 text-zinc-500">
                  Your account has been created. Continue with identity verification.
                </p>
              </div>

              <div className="mb-6 border border-amber-200 bg-amber-50 p-4 text-xs leading-6 text-amber-900">
                Development mode: the connected identity provider is a
                simulator. Do not enter your real Aadhaar number. Use a
                synthetic test identifier.
              </div>

              <form onSubmit={startIdentity} className="space-y-5">
                <Field
                  label="Synthetic test identifier"
                  value={identityNumber}
                  onChange={setIdentityNumber}
                  placeholder="12-digit test number"
                  maxLength={12}
                />

                <button
                  type="submit"
                  disabled={loading}
                  className="flex w-full items-center justify-center gap-2 rounded-sm bg-zinc-950 px-5 py-4 text-sm font-medium text-white hover:bg-zinc-800 disabled:opacity-50"
                >
                  {loading ? "Starting..." : "Continue"}
                  {!loading && <ArrowRight size={16} />}
                </button>
              </form>
            </>
          )}

          {step === 3 && (
            <>
              <div className="mb-8">
                <div className="mb-5 flex h-11 w-11 items-center justify-center rounded-full bg-zinc-100">
                  <ShieldCheck size={22} className="text-zinc-800" />
                </div>

                <h1 className="text-[30px] font-semibold tracking-tight text-zinc-950">
                  Confirm identity
                </h1>
                <p className="mt-2 text-sm leading-6 text-zinc-500">
                  Enter the verification code supplied by the development identity simulator.
                </p>
              </div>

              {mockOtp && (
                <div className="mb-6 border border-zinc-200 bg-zinc-50 p-5">
                  <p className="text-[10px] font-semibold uppercase tracking-wider text-zinc-500">
                    Development verification code
                  </p>
                  <p className="mt-2 font-mono text-3xl tracking-[0.25em] text-zinc-950">
                    {mockOtp}
                  </p>
                </div>
              )}

              <form onSubmit={confirmIdentity} className="space-y-5">
                <Field
                  label="Six-digit code"
                  value={otp}
                  onChange={(value) => setOtp(value.replace(/\D/g, "").slice(0, 6))}
                  placeholder="000000"
                  maxLength={6}
                />

                <button
                  type="submit"
                  disabled={loading}
                  className="flex w-full items-center justify-center gap-2 rounded-sm bg-zinc-950 px-5 py-4 text-sm font-medium text-white hover:bg-zinc-800 disabled:opacity-50"
                >
                  {loading ? "Verifying..." : "Verify identity"}
                  {!loading && <ArrowRight size={16} />}
                </button>
              </form>
            </>
          )}

          {step === 4 && (
            <>
              <div className="mb-8">
                <div className="mb-5 flex h-12 w-12 items-center justify-center rounded-full bg-green-50 text-green-700">
                  <CheckCircle2 size={25} />
                </div>

                <h1 className="text-[30px] font-semibold tracking-tight text-zinc-950">
                  Identity verified
                </h1>
                <p className="mt-2 text-sm leading-6 text-zinc-500">
                  Your identity check passed successfully.
                </p>
              </div>

              <div className="mb-6 border border-zinc-200 p-4">
                <div className="flex justify-between gap-4 text-sm">
                  <span className="text-zinc-500">Account</span>
                  <span className="font-medium text-zinc-900">
                    {citizen?.status}
                  </span>
                </div>
                <div className="mt-3 flex justify-between gap-4 text-sm">
                  <span className="text-zinc-500">Identity</span>
                  <span className="font-medium text-green-700">Passed</span>
                </div>
              </div>

              <div className="mb-6 border border-amber-200 bg-amber-50 p-4 text-xs leading-6 text-amber-900">
                Mobile number verification is not yet available in the
                current backend. The number was collected during
                registration but has not been OTP-verified.
              </div>

              <button
                type="button"
                onClick={runBackgroundCheck}
                disabled={loading}
                className="flex w-full items-center justify-center gap-2 rounded-sm bg-zinc-950 px-5 py-4 text-sm font-medium text-white hover:bg-zinc-800 disabled:opacity-50"
              >
                {loading ? "Processing..." : "Continue"}
                {!loading && <ArrowRight size={16} />}
              </button>
            </>
          )}

          {step === 5 && (
            <>
              <div className="mb-8">
                <div className="mb-5 flex h-12 w-12 items-center justify-center rounded-full bg-green-50 text-green-700">
                  <CheckCircle2 size={25} />
                </div>

                <h1 className="text-[30px] font-semibold tracking-tight text-zinc-950">
                  Verification results
                </h1>
                <p className="mt-2 text-sm leading-6 text-zinc-500">
                  The backend returned the following verification status.
                </p>
              </div>

              <div className="space-y-4 border border-zinc-200 p-5 text-sm">
                <div className="flex justify-between gap-4">
                  <span className="text-zinc-500">Account</span>
                  <strong>{verification?.citizen_status ?? "Unknown"}</strong>
                </div>
                <div className="flex justify-between gap-4">
                  <span className="text-zinc-500">Identity</span>
                  <strong>{verification?.identity?.status ?? "Unknown"}</strong>
                </div>
                <div className="flex justify-between gap-4">
                  <span className="text-zinc-500">Background</span>
                  <strong>{verification?.background?.status ?? "Unknown"}</strong>
                </div>
              </div>

              <div className="mt-6 border border-zinc-200 bg-zinc-50 p-4 text-sm leading-6 text-zinc-600">
                {verification?.can_submit_reports
                  ? "Your backend account is active and report submission is enabled."
                  : "Your account has not yet been activated for report submission. Check the verification statuses above."}
              </div>

              <button
                type="button"
                onClick={() => navigate("/dashboard")}
                className="mt-6 flex w-full items-center justify-center gap-2 rounded-sm bg-zinc-950 px-5 py-4 text-sm font-medium text-white hover:bg-zinc-800"
              >
                Continue to your console
                <ArrowRight size={16} />
              </button>
            </>
          )}
        </div>

        <p className="mt-6 text-center text-[11px] text-zinc-400">
          Your information is processed through the connected account services.
        </p>
      </div>
    </main>
  );
}

