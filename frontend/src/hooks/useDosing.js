import { useCallback, useEffect, useState } from "react";
import {
    balanceNutrients,
    confirmNutrientAdded,
    fetchDosingState,
    requestDosingCode,
    resetDosingShutoff,
    verifyDosingCode,
    setAutomaticDosing,
    startDose,
    stopDosing,
} from "../services/api.js";

/** Polls the dosing state every 3 s (doses take a few seconds) and wraps its actions. */
export default function useDosing() {
    const [state, setState] = useState(null);
    const [error, setError] = useState("");
    const [busy, setBusy] = useState(false);

    // Poll now and every 3 s
    useEffect(() => {
        let active = true;
        const poll = () => fetchDosingState().then(
            (next) => {
                if (!active) return;
                setState(next);
                setError("");
            },
            (err) => {
                if (active) setError(err.message);
            },
        );
        poll();
        const intervalId = setInterval(poll, 3000);
        return () => {
            active = false;
            clearInterval(intervalId);
        };
    }, []);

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
    const nutrientAdded = useCallback(() => runAction(confirmNutrientAdded), [runAction]);
    const balance = useCallback(() => runAction(balanceNutrients), [runAction]);

    // dosing access. Unlike runAction, these return the error message
    // (or "" on success) so the lock box can show it next to the code field
    const accessAction = useCallback(async (action) => {
        setBusy(true);
        try {
            setState(await action());
            return "";
        } catch (err) {
            return err.message;
        } finally {
            setBusy(false);
        }
    }, []);
    const requestCode = useCallback(() => accessAction(requestDosingCode), [accessAction]);
    const verifyCode = useCallback(
        (code) => accessAction(() => verifyDosingCode(code)),
        [accessAction],
    );

    return {
        state, error, busy, dose, stop, setAutomatic, reset, nutrientAdded, balance,
        requestCode, verifyCode,
    };
}
