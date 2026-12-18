/**
 * 页面布局组件
 * 功能：提供统一的页面结构，包含导航栏
 */

import { Outlet, Link, useLocation } from 'react-router-dom';

function Layout() {
  const location = useLocation();
  const isAdmin = location.pathname === '/admin';

  return (
    <div className="min-h-screen bg-gray-50">
      <header className="bg-white shadow-sm sticky top-0 z-20">
        <div className="max-w-7xl mx-auto px-4 py-4 flex justify-between items-center">
          {isAdmin && (
            <Link to="/" className="text-xl font-bold text-gray-800">
              部落冲突阵型库
            </Link>
          )}
          {isAdmin && (
            <nav className="flex gap-4">
              <Link 
                to="/" 
                className="px-4 py-2 rounded-lg transition-colors text-gray-600 hover:bg-gray-100"
              >
                返回首页
              </Link>
            </nav>
          )}
        </div>
      </header>
      
      <main>
        <Outlet />
      </main>

      {/* 腾讯问卷反馈入口 */}
      <div className="fixed right-0 bottom-[10%] z-50 flex h-25 w-8 items-center justify-center rounded-l-md bg-[#26B941] font-sans text-base leading-6 shadow-md transition-colors hover:bg-[#209c37]">
        <a
          href="https://wj.qq.com/s2/27764145/vz6x/"
          target="_blank"
          rel="noopener noreferrer"
          aria-label="填写反馈问卷（将在新标签页打开）"
          className="text-white no-underline [writing-mode:vertical-rl]"
        >
          问题反馈
        </a>
      </div>
    </div>
  );
}

export default Layout;
