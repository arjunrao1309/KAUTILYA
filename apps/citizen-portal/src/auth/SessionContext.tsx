import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import {
  getCurrentCitizen,
  getVerificationStatus,
  logoutCitizen,
  type Citizen,
  type VerificationStatus,
} from "@/lib/api";

interface SessionValue {
  citizen: Citizen | null;
  verification: VerificationStatus | null;
  ready: boolean;
  refresh: () => Promise<void>;
  signOut: () => Promise<void>;
}

const SessionContext = createContext<SessionValue | null>(null);

export function SessionProvider({ children }: { children: ReactNode }) {
  const [citizen, setCitizen] = useState<Citizen | null>(null);
  const [verification, setVerification] = useState<VerificationStatus | null>(null);
  const [ready, setReady] = useState(false);

  const refresh = useCallback(async () => {
    try {
      const current = await getCurrentCitizen();
      setCitizen(current);
      try {
        setVerification(await getVerificationStatus());
      } catch {
        setVerification(null);
      }
    } catch {
      setCitizen(null);
      setVerification(null);
    } finally {
      setReady(true);
    }
  }, []);

  const signOut = useCallback(async () => {
    try {
      await logoutCitizen();
    } finally {
      setCitizen(null);
      setVerification(null);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const value = useMemo(
    () => ({ citizen, verification, ready, refresh, signOut }),
    [citizen, verification, ready, refresh, signOut],
  );

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession(): SessionValue {
  const value = useContext(SessionContext);
  if (value === null) {
    throw new Error("useSession must be used inside a SessionProvider.");
  }
  return value;
}
