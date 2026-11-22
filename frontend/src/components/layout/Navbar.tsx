import React from 'react'
import { NavLink } from 'react-router-dom'
import { LayoutDashboard, FolderGit2, Settings, Terminal } from 'lucide-react'
import { ThemeSwitcher } from '@/components/ui/ThemeSwitcher'
import { Avatar } from '@/components/ui/Avatar'
import { Badge } from '@/components/ui/Badge'
import { useQuery } from '@tanstack/react-query'
import { api } from '@/services/apiClient'
import { cn } from '@/lib/utils'

export const Navbar: React.FC = () => {
  // Query backend /health to display live connection status
  const { isSuccess } = useQuery({
    queryKey: ['system-health'],
    queryFn: api.getHealth,
    refetchInterval: 30000,
    retry: 1,
  })

  const navLinks = [
    { to: '/dashboard', label: 'Dashboard', icon: <LayoutDashboard className="w-4 h-4" /> },
    { to: '/projects', label: 'Projects', icon: <FolderGit2 className="w-4 h-4" /> },
    { to: '/settings', label: 'Settings', icon: <Settings className="w-4 h-4" /> },
  ]

  return (
    <header className="sticky top-0 z-40 w-full bg-surface/90 backdrop-blur border-b border-border transition-colors duration-theme">
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 h-14 flex items-center justify-between">
        {/* Left: Brand Identity */}
        <div className="flex items-center space-x-6">
          <NavLink to="/dashboard" className="flex items-center space-x-2.5 group">
            <div className="w-8 h-8 rounded-input bg-accent flex items-center justify-center text-white shadow-subtle group-hover:bg-accent-hover transition-colors">
              <Terminal className="w-4 h-4" />
            </div>
            <div className="flex flex-col">
              <span className="font-heading font-bold text-sm tracking-tight text-text-primary flex items-center gap-1.5">
                DevPilot <span className="text-accent">AI</span>
                <span className="text-[10px] font-mono px-1.5 py-0.2 rounded bg-bg-secondary text-text-secondary border border-border/80">
                  v0.1
                </span>
              </span>
            </div>
          </NavLink>

          {/* Navigation Links */}
          <nav className="hidden md:flex items-center space-x-1">
            {navLinks.map((link) => (
              <NavLink
                key={link.to}
                to={link.to}
                className={({ isActive }) =>
                  cn(
                    'flex items-center space-x-2 px-3 py-1.5 text-xs font-medium rounded-input transition-colors duration-theme',
                    isActive
                      ? 'bg-accent-subtle text-accent font-semibold'
                      : 'text-text-secondary hover:text-text-primary hover:bg-bg-secondary'
                  )
                }
              >
                {link.icon}
                <span>{link.label}</span>
              </NavLink>
            ))}
          </nav>
        </div>

        {/* Right: Health Status, Theme Switcher, Avatar */}
        <div className="flex items-center space-x-3">
          {/* Backend Connection Badge */}
          <div className="hidden sm:flex items-center">
            {isSuccess ? (
              <Badge variant="success" size="sm" className="gap-1 font-mono">
                <span className="w-1.5 h-1.5 rounded-full bg-status-success animate-pulse" />
                API Online
              </Badge>
            ) : (
              <Badge variant="default" size="sm" className="gap-1 font-mono text-text-muted">
                <span className="w-1.5 h-1.5 rounded-full bg-text-muted" />
                API Standby
              </Badge>
            )}
          </div>

          <ThemeSwitcher />

          <div className="h-4 w-px bg-border/60 mx-1" />

          <Avatar name="Senior Engineer" size="sm" />
        </div>
      </div>
    </header>
  )
}
