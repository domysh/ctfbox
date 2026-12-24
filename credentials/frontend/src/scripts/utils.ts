import { useLocalStorage } from "@mantine/hooks"
import { useCallback, useState } from "react";
import { ApiError, Session } from "./net";

export const useSession = () => useLocalStorage<Session | null>({
    key: 'session',
    defaultValue: null,
    // Without this the first render has no session, and a reload logs you out.
    getInitialValueInEffect: false,
})

/** The token of the current session, and what to do when a request with it fails. */
export const useApi = () => {
    const [session, setSession] = useSession();
    const [error, setError] = useState('');

    const onError = useCallback((err: ApiError) => {
        // 401 expired or missing, 403 of the other role, 422 not a token at all.
        if ([401, 403, 422].includes(err.status ?? 0)) {
            setSession(null);
        } else {
            setError(err.message);
        }
    }, [setSession]);

    return { token: session?.token ?? '', error, setError, onError };
}
