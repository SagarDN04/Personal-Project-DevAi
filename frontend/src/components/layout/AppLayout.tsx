import React from 'react'
import { Outlet, NavLink } from 'react-router-dom'
import { Navbar } from './Navbar'
import { LayoutDashboard, FolderGit2, Settings } from 'lucide-react'
import { cn } from '@/lib/utils'

export const AppLayout: React.FC = () => {
  const mobileNav = [
    { to: '/dashboard', label: 'Dashboard', icon: <LayoutDashboard className="w-4 h-4" /> },
    { to: '/projects', label: 'Projects', icon: <FolderGit2 className="w-4 h-4" /> },
    { to: '/settings', label: 'Settings', icon: <Settings className="w-4 h-4" /> },
  ]

  return (
    <div className="min-h-screen flex flex-col bg-bg text-text-primary transition-colors duration-theme">
      <Navbar />

      <main className="flex-1 pb-16 md:pb-0">
        <Outlet />
      </main>

      {/* Mobile Bottom Navigation Bar */}
      <nav className="md:hidden fixed bottom-0 left-0 right-0 z-40 bg-surface/95 backdrop-blur border-t border-border flex items-center justify-around py-2 px-4 shadow-overlay">
        {mobileNav.map((link) => (
          <NavLink
            key={link.to}
            to={link.to}
            className={({ isActive }) =>
              cn(
                'flex flex-col items-center justify-center space-y-1 py-1 px-3 text-[11px] font-medium rounded-input transition-colors',
                isActive ? 'text-accent font-semibold' : 'text-text-secondary hover:text-text-primary'
              )
            }
          >
            {link.icon}
            <span>{link.label}</span>
          </NavLink>
        ))}
      </nav>
    </div>
  )
}
