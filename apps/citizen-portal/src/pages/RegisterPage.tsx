import { useMemo, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  Check,
  CheckCircle2,
  Eye,
  EyeOff,
  Fingerprint,
  LockKeyhole,
  Mail,
  Phone,
  ShieldCheck,
  UserRound,
} from "lucide-react";
import { registerCitizen } from "@/lib/api";

type FormValues = {
  fullName: string;
  email: string;
  phone: string;
  password: string;
  confirmPassword: string;
};

const initialValues: FormValues = {
  fullName: "",
  email: "",
  phone: "",
  password: "",
  confirmPassword: "",
};

export default function RegisterPage() {
  const navigate = useNavigate();

  const [values, setValues] = useState<FormValues>(initialValues);
  const [acceptTerms, setAcceptTerms] = useState(false);
  const [showPassword, setShowPassword] = useState(false);
  const [showConfirmation, setShowConfirmation] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [created, setCreated] = useState(false);
  const [citizenName, setCitizenName] = useState("");

  const passwordChecks = useMemo(() => {
    const localPart = values.email.split("@")[0]?.toLowerCase() ?? "";

    return [
      {
        label: "At least 10 characters",
        passed: values.password.length >= 10,
      },
      {
        label: "No more than 128 characters",
        passed: values.password.length <= 128 && values.password.length > 0,
      },
      {
        label: "At least 5 unique characters",
        passed: new Set(values.password).size >= 5,
      },
      {
        label: "Does not contain your email username",
        passed:
          localPart.length === 0 ||
          !values.password.toLowerCase().includes(localPart),
      },
    ];
  }, [values.password, values.email]);

  const passwordValid = passwordChecks.every((check) => check.passed);

  function updateField(field: keyof FormValues, value: string) {
    setValues((current) => ({ ...current, [field]: value }));
    setError("");
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");

    if (values.fullName.trim().length < 2) {
      setError("Please enter your full name.");
      return;
    }

    if (!values.email.trim()) {
      setError("Please enter your email address.");
      return;
    }

    if (!passwordValid) {
      setError("Your password does not meet all the requirements.");
      return;
    }

    if (values.password !== values.confirmPassword) {
      setError("Your passwords do not match.");
      return;
    }

    if (!acceptTerms) {
      setError("Please accept the terms and conditions to continue.");
      return;
    }

    setLoading(true);

    try {
      const citizen = await registerCitizen({
        full_name: values.fullName.trim(),
        email: values.email.trim().toLowerCase(),
        phone: values.phone.trim() || undefined,
        password: values.password,
        accept_terms: true,
      });

      setCitizenName(citizen.full_name);
      setCreated(true);
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Registration failed. Please try again.",
      );
    } finally {
      setLoading(false);
    }
  }

  if (created) {
    return (
      <div className="min-h-[80vh] bg-canvas px-5 py-14 sm:px-8 sm:py-20">
        <div className="mx-auto max-w-2xl">
          <div className="border border-line bg-white p-7 shadow-sm sm:p-12">
            <div className="flex h-14 w-14 items-center justify-center bg-green-50 text-green-700">
              <CheckCircle2 size={30} />
            </div>

            <p className="mt-8 font-mono text-xs uppercase tracking-[0.22em] text-saffron-600">
              Registration completed
            </p>

            <h1 className="mt-3 text-3xl font-bold text-ink-950 sm:text-4xl">
              Your citizen account has been created.
            </h1>

            <p className="mt-5 leading-relaxed text-fg-muted">
              Welcome to KAUTILYA, {citizenName}. Your account has been
              successfully registered. Your identity verification is the
              next step.
            </p>

            <div className="mt-9 border border-line bg-canvas p-5">
              <div className="flex items-center justify-between gap-4">
                <span className="font-mono text-xs uppercase tracking-widest text-fg-muted">
                  Account status
                </span>
                <span className="bg-amber-100 px-3 py-1 font-mono text-xs font-semibold uppercase tracking-wider text-amber-800">
                  Pending verification
                </span>
              </div>

              <div className="mt-5 flex items-start gap-3">
                <Fingerprint className="mt-0.5 h-5 w-5 shrink-0 text-saffron-600" />
                <div>
                  <p className="text-sm font-semibold text-ink-950">
                    Identity verification required
                  </p>
                  <p className="mt-1 text-sm leading-relaxed text-fg-muted">
                    Your account is registered. Complete the identity and
                    background verification process before accessing
                    report-submission privileges.
                  </p>
                </div>
              </div>
            </div>

            <div className="mt-8 flex flex-col gap-3 sm:flex-row">
              <button
                type="button"
                onClick={() => navigate("/verify")}
                className="inline-flex flex-1 items-center justify-center gap-2 bg-ink-950 px-6 py-4 font-mono text-xs font-semibold uppercase tracking-widest text-white transition hover:bg-ink-800"
              >
                Continue to verification
                <ArrowRight size={16} />
              </button>

              <Link
                to="/"
                className="inline-flex items-center justify-center border border-line px-6 py-4 font-mono text-xs uppercase tracking-widest text-ink-800 transition hover:bg-canvas"
              >
                Return home
              </Link>
            </div>

            <p className="mt-5 text-xs leading-relaxed text-fg-muted">
              The verification page is the next implementation stage. Your
              registration and server-side session have already been created.
            </p>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="bg-canvas">
      <div className="mx-auto grid min-h-[780px] max-w-7xl lg:grid-cols-12">
        {/* Institutional information panel */}

        <aside className="relative overflow-hidden bg-ink-950 px-7 py-12 text-white sm:px-12 lg:col-span-5 lg:px-14 lg:py-16">
          <div className="pointer-events-none absolute -right-28 -top-28 h-80 w-80 rounded-full border border-ink-700/70" />
          <div className="pointer-events-none absolute -right-16 -top-16 h-56 w-56 rounded-full border border-ink-700/70" />

          <div className="relative flex h-full flex-col">
            <div className="flex items-center gap-3">
              <div className="flex h-10 w-10 items-center justify-center border border-saffron-400 text-saffron-400">
                <ShieldCheck size={22} />
              </div>
              <div>
                <p className="font-display text-lg font-bold tracking-wide">
                  KAUTILYA
                </p>
                <p className="font-mono text-[9px] uppercase tracking-[0.2em] text-ink-400">
                  Citizen Intelligence Portal
                </p>
              </div>
            </div>

            <div className="my-auto py-14">
              <p className="font-mono text-xs uppercase tracking-[0.24em] text-saffron-400">
                Citizen access / 001
              </p>

              <h1 className="mt-7 max-w-md text-4xl font-bold leading-[1.13] tracking-tight sm:text-5xl">
                A safer nation begins with{" "}
                <span className="text-saffron-400">informed citizens.</span>
              </h1>

              <p className="mt-7 max-w-md text-sm leading-7 text-ink-300">
                Create your secure citizen account to access the KAUTILYA
                public reporting system. Every submission enters a
                structured process designed for responsible information
                handling and human review.
              </p>

              <div className="mt-12 space-y-5 border-t border-ink-800 pt-8">
                <div className="flex items-start gap-4">
                  <LockKeyhole className="mt-0.5 h-5 w-5 shrink-0 text-saffron-400" />
                  <div>
                    <p className="text-sm font-semibold text-white">
                      Secure account sessions
                    </p>
                    <p className="mt-1 text-xs leading-relaxed text-ink-400">
                      Server-managed authentication and protected sessions.
                    </p>
                  </div>
                </div>

                <div className="flex items-start gap-4">
                  <Fingerprint className="mt-0.5 h-5 w-5 shrink-0 text-saffron-400" />
                  <div>
                    <p className="text-sm font-semibold text-white">
                      Identity verification
                    </p>
                    <p className="mt-1 text-xs leading-relaxed text-ink-400">
                      A separate verification process follows registration.
                    </p>
                  </div>
                </div>

                <div className="flex items-start gap-4">
                  <ShieldCheck className="mt-0.5 h-5 w-5 shrink-0 text-saffron-400" />
                  <div>
                    <p className="text-sm font-semibold text-white">
                      Responsible reporting
                    </p>
                    <p className="mt-1 text-xs leading-relaxed text-ink-400">
                      Reports are handled through structured review workflows.
                    </p>
                  </div>
                </div>
              </div>
            </div>

            <div className="border-t border-ink-800 pt-5">
              <p className="font-mono text-[10px] uppercase tracking-[0.18em] text-ink-500">
                With Humanity, For Humanity.
              </p>
            </div>
          </div>
        </aside>

        {/* Registration form */}

        <section className="px-6 py-12 sm:px-12 lg:col-span-7 lg:px-16 lg:py-16">
          <div className="mx-auto max-w-xl">
            <Link
              to="/"
              className="inline-flex items-center gap-2 font-mono text-[11px] uppercase tracking-widest text-fg-muted transition hover:text-ink-950"
            >
              <ArrowLeft size={14} />
              Back to homepage
            </Link>

            <div className="mt-12">
              <p className="font-mono text-xs uppercase tracking-[0.2em] text-saffron-600">
                Citizen registration / 01
              </p>

              <h2 className="mt-3 text-3xl font-bold tracking-tight text-ink-950 sm:text-4xl">
                Create your account
              </h2>

              <p className="mt-3 text-sm leading-relaxed text-fg-muted">
                Enter your details below to establish your KAUTILYA citizen
                account.
              </p>
            </div>

            <form onSubmit={handleSubmit} className="mt-10 space-y-6">
              {/* Full name */}

              <div>
                <label
                  htmlFor="fullName"
                  className="mb-2 block font-mono text-[11px] font-semibold uppercase tracking-widest text-ink-700"
                >
                  Full legal name <span className="text-danger-600">*</span>
                </label>

                <div className="relative">
                  <UserRound className="absolute left-4 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-400" />
                  <input
                    id="fullName"
                    name="fullName"
                    type="text"
                    autoComplete="name"
                    required
                    minLength={2}
                    maxLength={160}
                    value={values.fullName}
                    onChange={(event) =>
                      updateField("fullName", event.target.value)
                    }
                    placeholder="Enter your full name"
                    className="h-13 w-full border border-line bg-white pl-11 pr-4 text-sm text-ink-950 outline-none transition placeholder:text-ink-400 focus:border-saffron-500 focus:ring-1 focus:ring-saffron-500"
                  />
                </div>
              </div>

              {/* Email */}

              <div>
                <label
                  htmlFor="email"
                  className="mb-2 block font-mono text-[11px] font-semibold uppercase tracking-widest text-ink-700"
                >
                  Email address <span className="text-danger-600">*</span>
                </label>

                <div className="relative">
                  <Mail className="absolute left-4 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-400" />
                  <input
                    id="email"
                    name="email"
                    type="email"
                    autoComplete="email"
                    required
                    maxLength={254}
                    value={values.email}
                    onChange={(event) =>
                      updateField("email", event.target.value)
                    }
                    placeholder="you@example.com"
                    className="h-13 w-full border border-line bg-white pl-11 pr-4 text-sm text-ink-950 outline-none transition placeholder:text-ink-400 focus:border-saffron-500 focus:ring-1 focus:ring-saffron-500"
                  />
                </div>
              </div>

              {/* Phone */}

              <div>
                <label
                  htmlFor="phone"
                  className="mb-2 block font-mono text-[11px] font-semibold uppercase tracking-widest text-ink-700"
                >
                  Phone number{" "}
                  <span className="font-normal normal-case tracking-normal text-ink-400">
                    (optional)
                  </span>
                </label>

                <div className="relative">
                  <Phone className="absolute left-4 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-400" />
                  <input
                    id="phone"
                    name="phone"
                    type="tel"
                    autoComplete="tel"
                    maxLength={32}
                    value={values.phone}
                    onChange={(event) =>
                      updateField("phone", event.target.value)
                    }
                    placeholder="+91 98765 43210"
                    className="h-13 w-full border border-line bg-white pl-11 pr-4 text-sm text-ink-950 outline-none transition placeholder:text-ink-400 focus:border-saffron-500 focus:ring-1 focus:ring-saffron-500"
                  />
                </div>
              </div>

              {/* Password */}

              <div>
                <label
                  htmlFor="password"
                  className="mb-2 block font-mono text-[11px] font-semibold uppercase tracking-widest text-ink-700"
                >
                  Create password <span className="text-danger-600">*</span>
                </label>

                <div className="relative">
                  <LockKeyhole className="absolute left-4 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-400" />
                  <input
                    id="password"
                    name="password"
                    type={showPassword ? "text" : "password"}
                    autoComplete="new-password"
                    required
                    minLength={10}
                    maxLength={128}
                    value={values.password}
                    onChange={(event) =>
                      updateField("password", event.target.value)
                    }
                    placeholder="Create a strong password"
                    className="h-13 w-full border border-line bg-white pl-11 pr-12 text-sm text-ink-950 outline-none transition placeholder:text-ink-400 focus:border-saffron-500 focus:ring-1 focus:ring-saffron-500"
                  />

                  <button
                    type="button"
                    aria-label={showPassword ? "Hide password" : "Show password"}
                    onClick={() => setShowPassword(!showPassword)}
                    className="absolute right-4 top-1/2 -translate-y-1/2 text-ink-400 transition hover:text-ink-950"
                  >
                    {showPassword ? <EyeOff size={17} /> : <Eye size={17} />}
                  </button>
                </div>

                <div className="mt-4 border border-line bg-white p-4">
                  <p className="font-mono text-[10px] font-semibold uppercase tracking-widest text-ink-700">
                    Password requirements
                  </p>

                  <div className="mt-3 grid gap-2 sm:grid-cols-2">
                    {passwordChecks.map((check) => (
                      <div
                        key={check.label}
                        className="flex items-center gap-2 text-xs"
                      >
                        <span
                          className={
                            check.passed
                              ? "text-green-700"
                              : "text-ink-400"
                          }
                        >
                          <Check size={13} />
                        </span>
                        <span
                          className={
                            check.passed
                              ? "text-green-800"
                              : "text-fg-muted"
                          }
                        >
                          {check.label}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              </div>

              {/* Confirm password */}

              <div>
                <label
                  htmlFor="confirmPassword"
                  className="mb-2 block font-mono text-[11px] font-semibold uppercase tracking-widest text-ink-700"
                >
                  Confirm password <span className="text-danger-600">*</span>
                </label>

                <div className="relative">
                  <LockKeyhole className="absolute left-4 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-400" />
                  <input
                    id="confirmPassword"
                    name="confirmPassword"
                    type={showConfirmation ? "text" : "password"}
                    autoComplete="new-password"
                    required
                    value={values.confirmPassword}
                    onChange={(event) =>
                      updateField("confirmPassword", event.target.value)
                    }
                    placeholder="Enter your password again"
                    className="h-13 w-full border border-line bg-white pl-11 pr-12 text-sm text-ink-950 outline-none transition placeholder:text-ink-400 focus:border-saffron-500 focus:ring-1 focus:ring-saffron-500"
                  />

                  <button
                    type="button"
                    aria-label={
                      showConfirmation ? "Hide password" : "Show password"
                    }
                    onClick={() => setShowConfirmation(!showConfirmation)}
                    className="absolute right-4 top-1/2 -translate-y-1/2 text-ink-400 transition hover:text-ink-950"
                  >
                    {showConfirmation ? (
                      <EyeOff size={17} />
                    ) : (
                      <Eye size={17} />
                    )}
                  </button>
                </div>

                {values.confirmPassword.length > 0 && (
                  <p
                    className={`mt-2 text-xs ${
                      values.password === values.confirmPassword
                        ? "text-green-700"
                        : "text-danger-600"
                    }`}
                  >
                    {values.password === values.confirmPassword
                      ? "Passwords match."
                      : "Passwords do not match."}
                  </p>
                )}
              </div>

              {/* Consent */}

              <label className="flex cursor-pointer items-start gap-3 border border-line bg-white p-4">
                <input
                  type="checkbox"
                  checked={acceptTerms}
                  onChange={(event) => {
                    setAcceptTerms(event.target.checked);
                    setError("");
                  }}
                  className="mt-0.5 h-4 w-4 shrink-0 accent-amber-600"
                />

                <span className="text-xs leading-relaxed text-fg-muted">
                  I have read and agree to the applicable terms and conditions,
                  privacy policy and identity verification requirements. I
                  understand that registration does not itself grant access to
                  report submission.
                  <span className="text-danger-600"> *</span>
                </span>
              </label>

              {/* Error */}

              {error && (
                <div
                  role="alert"
                  className="flex items-start gap-3 border border-red-200 bg-red-50 p-4 text-sm text-red-800"
                >
                  <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                  <p>{error}</p>
                </div>
              )}

              {/* Submit */}

              <button
                type="submit"
                disabled={loading}
                className="flex min-h-14 w-full items-center justify-center gap-3 bg-ink-950 px-6 py-4 font-mono text-xs font-semibold uppercase tracking-[0.16em] text-white transition hover:bg-ink-800 disabled:cursor-not-allowed disabled:opacity-60"
              >
                {loading ? (
                  <>
                    <span className="h-4 w-4 animate-spin rounded-full border-2 border-white/30 border-t-white" />
                    Creating account...
                  </>
                ) : (
                  <>
                    Create citizen account
                    <ArrowRight size={16} />
                  </>
                )}
              </button>

              <p className="text-center text-sm text-fg-muted">
                Already registered?{" "}
                <Link
                  to="/login"
                  className="font-semibold text-ink-950 underline decoration-saffron-500 underline-offset-4 transition hover:text-saffron-700"
                >
                  Sign in
                </Link>
              </p>
            </form>

            <div className="mt-10 flex items-center justify-center gap-2 border-t border-line pt-6 text-[10px] text-ink-400">
              <LockKeyhole size={12} />
              <span className="font-mono uppercase tracking-widest">
                Secure registration / KAUTILYA
              </span>
            </div>
          </div>
        </section>
      </div>
    </div>
  );
}
