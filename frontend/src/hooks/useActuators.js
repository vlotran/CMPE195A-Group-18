import { useCallback, useEffect, useState } from "react";
import {
    fetchActuatorState,
    saveLightSchedule,
    setAutomaticControl,
    setActuatorState,
} from "../services/api.js";

export default function useActuators() {
    const [state, setState] = useState(null);
    const [error, setError] = useState("");
    const [busy, setBusy] = useState(false);

    // Poll now and every 5 s. State is only set in the promise callbacks, never
    // directly in the effect body 
    useEffect(() => {
        let active = true;
        const poll = () => fetchActuatorState().then(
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
        const intervalId = setInterval(poll, 5000);
        return () => {
            active = false;
            clearInterval(intervalId);
        };
    }, []);

    const runAction = useCallback(async (action) => {
        setBusy(true);
        setError("");
        try {
            const nextState = await action();
            setState(nextState);
            return true;
        } catch (err) {
            setError(err.message);
            return false;
        } finally {
            setBusy(false);
        }
    }, []);

    const setOutput = useCallback(
        (actuator, on) => runAction(() => setActuatorState(actuator, on)),
        [runAction],
    );
    const updateLightSchedule = useCallback(
        (schedule) => runAction(() => saveLightSchedule(schedule)),
        [runAction],
    );
    const setAutomatic = useCallback(
        (enabled) => runAction(() => setAutomaticControl(enabled)),
        [runAction],
    );

    return { state, error, busy, setOutput, updateLightSchedule, setAutomatic };
}
