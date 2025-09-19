import React, {
  createContext,
  useContext,
  useState,
  useEffect,
  ReactNode,
  useCallback,
} from "react";

interface User {
  id: number;
  name: string;
  email: string;
  // Ajoutez d'autres champs si nécessaire (roles, avatar, ...)
}

interface AuthResult {
  success: boolean;
  error?: string;
}

interface AuthContextType {
  user: User | null;
  isAuthenticated: boolean;
  loading: boolean;
  login: (email: string, password: string) => Promise<AuthResult>;
  signup: (name: string, email: string, password: string) => Promise<AuthResult>;
  logout: () => void;
  refreshUser: () => Promise<void>;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

export const useAuth = (): AuthContextType => {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error("useAuth must be used within an AuthProvider");
  }
  return context;
};

interface AuthProviderProps {
  children: ReactNode;
}

const API_BASE =
  (import.meta as any).env?.VITE_API_URL || "http://localhost:8000/api/v1";
const TOKEN_STORAGE_KEY = "auth_token";

const getAuthHeaders = (token?: string) => {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/json",
  };
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  } else {
    const stored = localStorage.getItem(TOKEN_STORAGE_KEY);
    if (stored) headers["Authorization"] = `Bearer ${stored}`;
  }
  return headers;
};

export const AuthProvider: React.FC<AuthProviderProps> = ({ children }) => {
  const [user, setUser] = useState<User | null>(null);
  const [isAuthenticated, setIsAuthenticated] = useState<boolean>(false);
  const [loading, setLoading] = useState<boolean>(true);

  const handleLogout = useCallback(() => {
    localStorage.removeItem(TOKEN_STORAGE_KEY);
    setUser(null);
    setIsAuthenticated(false);
  }, []);

  const refreshUser = useCallback(async (): Promise<void> => {
    const token = localStorage.getItem(TOKEN_STORAGE_KEY);
    if (!token) {
      setLoading(false);
      handleLogout();
      return;
    }

    try {
      setLoading(true);
      const res = await fetch(`${API_BASE}/auth/me`, {
        method: "GET",
        headers: getAuthHeaders(token),
      });

      if (!res.ok) {
        // token invalide ou autre -> deconnecter
        handleLogout();
        return;
      }

      const data = await res.json();
      // adapter selon la forme renvoyée par votre backend
      // on suppose { user: { id, name, email } } ou directement { id, name, email }
      const fetchedUser: User =
        data.user && typeof data.user === "object" ? data.user : data;
      setUser(fetchedUser);
      setIsAuthenticated(true);
    } catch (err) {
      console.error("refreshUser error:", err);
      handleLogout();
    } finally {
      setLoading(false);
    }
  }, [handleLogout]);

  useEffect(() => {
    // Au démarrage de l'app, récupérer l'utilisateur si token présent
    refreshUser();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const login = async (
    email: string,
    password: string
  ): Promise<AuthResult> => {
    try {
      setLoading(true);
      const res = await fetch(`${API_BASE}/auth/login`, {
        method: "POST",
        headers: getAuthHeaders(),
        body: JSON.stringify({ email, password }),
      });

      const data = await res.json().catch(() => ({}));

      if (!res.ok) {
        const message =
          data?.detail || data?.error || data?.message || "Login failed";
        return { success: false, error: String(message) };
      }

      // On s'attend à { access_token: "...", token_type: "bearer", user: { ... } }
      const token =
        data.access_token || data.token || data.accessToken || data.jwt || null;
      const returnedUser =
        data.user && typeof data.user === "object" ? data.user : data;

      if (!token) {
        // Si backend renvoie token différemment, adapte ici
        return { success: false, error: "No token returned from server" };
      }

      localStorage.setItem(TOKEN_STORAGE_KEY, token);
      setUser(returnedUser as User);
      setIsAuthenticated(true);

      return { success: true };
    } catch (err) {
      console.error("login error:", err);
      return { success: false, error: "Erreur de connexion" };
    } finally {
      setLoading(false);
    }
  };

  const signup = async (
    name: string,
    email: string,
    password: string
  ): Promise<AuthResult> => {
    try {
      setLoading(true);
      const res = await fetch(`${API_BASE}/auth/register`, {
        method: "POST",
        headers: getAuthHeaders(),
        body: JSON.stringify({ name, email, password }),
      });

      const data = await res.json().catch(() => ({}));

      if (!res.ok) {
        const message =
          data?.detail || data?.error || data?.message || "Signup failed";
        return { success: false, error: String(message) };
      }

      // On s'attend à ce que le signup renvoie token + user (comme login)
      const token =
        data.access_token || data.token || data.accessToken || data.jwt || null;
      const returnedUser =
        data.user && typeof data.user === "object" ? data.user : data;

      if (token) {
        localStorage.setItem(TOKEN_STORAGE_KEY, token);
        setUser(returnedUser as User);
        setIsAuthenticated(true);
        return { success: true };
      }

      // Si le backend ne renvoie pas de token, tenter de refreshUser
      await refreshUser();
      return { success: true };
    } catch (err) {
      console.error("signup error:", err);
      return { success: false, error: "Erreur lors de l'inscription" };
    } finally {
      setLoading(false);
    }
  };

  const logout = () => {
    // Optionnel: appeler endpoint de logout si votre backend le propose
    // fetch(`${API_BASE}/auth/logout`, { method: "POST", headers: getAuthHeaders() }).catch(()=>{});
    handleLogout();
  };

  const contextValue: AuthContextType = {
    user,
    isAuthenticated,
    loading,
    login,
    signup,
    logout,
    refreshUser,
  };

  return (
    <AuthContext.Provider value={contextValue}>
      {children}
    </AuthContext.Provider>
  );
};
