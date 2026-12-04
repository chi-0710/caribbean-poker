/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './admin.html', './src/**/*.{vue,js,ts,jsx,tsx}'],
  theme: {
    extend: {
      colors: {
        felt: {
          DEFAULT: '#0f5132',
          dark: '#093520',
          light: '#166e45',
        },
        gold: {
          DEFAULT: '#eab308',
          light: '#fde047',
          dark: '#a16207',
        },
      },
      fontFamily: {
        display: ['Georgia', '"Noto Serif SC"', '"Songti SC"', '"STSong"', 'serif'],
      },
      keyframes: {
        'fade-up': {
          '0%': { opacity: '0', transform: 'translateY(16px)' },
          '100%': { opacity: '1', transform: 'translateY(0)' },
        },
        'fade-in': {
          '0%': { opacity: '0' },
          '100%': { opacity: '1' },
        },
        'pop-in': {
          '0%': { opacity: '0', transform: 'scale(0.6)' },
          '60%': { opacity: '1', transform: 'scale(1.08)' },
          '100%': { opacity: '1', transform: 'scale(1)' },
        },
        float: {
          '0%, 100%': { transform: 'translateY(0) rotate(var(--r, 0deg))' },
          '50%': { transform: 'translateY(-14px) rotate(var(--r, 0deg))' },
        },
        shimmer: {
          '0%': { backgroundPosition: '-200% 0' },
          '100%': { backgroundPosition: '200% 0' },
        },
        'glow-pulse': {
          '0%, 100%': { boxShadow: '0 0 0 0 rgba(251,191,36,0.55), 0 0 18px 2px rgba(251,191,36,0.25)' },
          '50%': { boxShadow: '0 0 0 6px rgba(251,191,36,0), 0 0 30px 6px rgba(251,191,36,0.45)' },
        },
        'win-glow': {
          '0%, 100%': { boxShadow: '0 0 0 1px rgba(52,211,153,0.7), 0 0 22px 4px rgba(52,211,153,0.35)' },
          '50%': { boxShadow: '0 0 0 2px rgba(52,211,153,1), 0 0 40px 10px rgba(52,211,153,0.55)' },
        },
        'float-up': {
          '0%': { opacity: '0', transform: 'translateY(10px) scale(0.8)' },
          '20%': { opacity: '1', transform: 'translateY(0) scale(1.15)' },
          '35%': { transform: 'translateY(-2px) scale(1)' },
          '100%': { opacity: '1', transform: 'translateY(-4px) scale(1)' },
        },
        'chip-drop': {
          '0%': { opacity: '0', transform: 'translateY(-40px) scale(1.3) rotate(-90deg)' },
          '70%': { opacity: '1', transform: 'translateY(3px) scale(0.95) rotate(8deg)' },
          '100%': { opacity: '1', transform: 'translateY(0) scale(1) rotate(0)' },
        },
        'spin-slow': {
          '0%': { transform: 'rotate(0deg)' },
          '100%': { transform: 'rotate(360deg)' },
        },
        shake: {
          '0%, 100%': { transform: 'translateX(0)' },
          '20%, 60%': { transform: 'translateX(-5px)' },
          '40%, 80%': { transform: 'translateX(5px)' },
        },
        'slide-down': {
          '0%': { opacity: '0', transform: 'translate(-50%, -24px)' },
          '100%': { opacity: '1', transform: 'translate(-50%, 0)' },
        },
      },
      animation: {
        'fade-up': 'fade-up 0.55s cubic-bezier(0.22, 1, 0.36, 1) both',
        'fade-in': 'fade-in 0.4s ease-out both',
        'pop-in': 'pop-in 0.45s cubic-bezier(0.34, 1.56, 0.64, 1) both',
        float: 'float 6s ease-in-out infinite',
        shimmer: 'shimmer 3s linear infinite',
        'glow-pulse': 'glow-pulse 1.6s ease-in-out infinite',
        'win-glow': 'win-glow 1.4s ease-in-out infinite',
        'float-up': 'float-up 0.9s cubic-bezier(0.22, 1, 0.36, 1) both',
        'chip-drop': 'chip-drop 0.5s cubic-bezier(0.34, 1.56, 0.64, 1) both',
        'spin-slow': 'spin-slow 18s linear infinite',
        shake: 'shake 0.45s ease-in-out',
      },
    },
  },
  plugins: [],
}
