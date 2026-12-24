import { BrowserRouter as Router, Route, Routes, Navigate } from 'react-router-dom';
import { AdminLogin, UserLogin } from './components/LoginForm';
import { UserTeamPage } from './components/UserTeam';
import { AdminDashboard } from './components/AdminDashboard';
import { useSession } from './scripts/utils';

function App() {
    const [session] = useSession();
    const isAdmin = session?.admin === true;
    const isUser = session?.admin === false;
    const home = isAdmin ? "/admin/dashboard" : isUser ? "/user/team" : "/user";

    return (
        <Router>
            <Routes>
                <Route path="/user" element={session ? <Navigate to={home} replace /> : <UserLogin />} />
                <Route path="/user/team" element={isUser ? <UserTeamPage /> : <Navigate to="/user" replace />} />
                <Route path="/admin" element={isAdmin ? <Navigate to={home} replace /> : <AdminLogin />} />
                <Route path="/admin/dashboard" element={isAdmin ? <AdminDashboard /> : <Navigate to="/admin" replace />} />
                <Route path="*" element={<Navigate to={home} replace />} />
            </Routes>
        </Router>
    );
}

export default App;
