import { useCallback, useEffect, useState } from "react";
import {
    confirmBaseBAdded,
    fetchDosingState,
    resetDosingShutoff,
    setAutomaticDosing,
    startDose,
    stopDosing,
} from "../services/api.js";

/** Polls the dosing state every 3 s (doses take a few seconds) and wraps its actions. */
export default function useDosing() {
    const [state, setState] = useState(null);
    const [error, setError] = useState("");
    const [busy, setBusy] = useState(false);

    const refresh = useCallback(async () => {
        try {
            setState(await fetchDosingState());
            setError("");
        } catch (err) {
            setError(err.message);
        }
    }, []);

    useEffect(() => {
        refresh();
        const intervalId = setInterval(refresh, 3000);
        return () => clearInterval(intervalId);
    }, [refresh]);

    const runAction = useCallback(async (action) => {
        setBusy(true);
        setError("");
        try {
            setState(await action());
            return true;
        } catch (err) {
            setError(err.message);
            return false;
        } finally {
            setBusy(false);
        }
    }, []);

    const dose = useCallback((pump, ml) => runAction(() => startDose(pump, ml)), [runAction]);
    const stop = useCallback(() => runAction(stopDosing), [runAction]);
    const setAutomatic = useCallback(
        (next) => runAction(() => setAutomaticDosing(next)),
        [runAction],
    );
    const reset = useCallback(() => runAction(resetDosingShutoff), [runAction]);
    const baseBAdded = useCallback(() => runAction(confirmBaseBAdded), [runAction]);

    return { state, error, busy, dose, stop, setAutomatic, reset, baseBAdded };
}
