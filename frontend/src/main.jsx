import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './styles/theme.css'
import './styles/index.css'
import './styles/typography.css'   // the 3 project fonts - after index.css so they replace its default
//Switch between these to test for mocking data and real data when connecting to backend
import App from './App.jsx'
import { TempUnitProvider } from "./contexts/TempUnitContext.jsx";
import { ThemeProvider } from "./contexts/ThemeContext.jsx";
import { AirSensorProvider } from "./contexts/AirSensorContext.jsx";
import AppDemo from "./AppDemo.jsx";

createRoot(document.getElementById("root")).render(
    <StrictMode>
        <ThemeProvider>
            <TempUnitProvider>
                <AirSensorProvider>
                    <App />
                </AirSensorProvider>
            </TempUnitProvider>
        </ThemeProvider>
    </StrictMode>
);