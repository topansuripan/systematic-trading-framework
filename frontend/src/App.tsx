import { NavLink, Route, Routes } from "react-router-dom";
import BacktestLab from "./pages/BacktestLab";
import Results from "./pages/Results";
import Presets from "./pages/Presets";
import Live from "./pages/Live";

export default function App() {
  return (
    <div className="app">
      <aside className="sidebar">
        <div className="brand">
          Trading Lab
          <small>Systematic backtest dashboard</small>
        </div>
        <nav className="nav">
          <NavLink to="/" end>
            Backtest Lab
          </NavLink>
          <NavLink to="/results">Results</NavLink>
          <NavLink to="/presets">Presets</NavLink>
          <NavLink to="/live">Live</NavLink>
        </nav>
      </aside>
      <main className="content">
        <Routes>
          <Route path="/" element={<BacktestLab />} />
          <Route path="/results" element={<Results />} />
          <Route path="/presets" element={<Presets />} />
          <Route path="/live" element={<Live />} />
        </Routes>
      </main>
    </div>
  );
}
