// 麻雀コーチ.exe: ダブルクリックで、サーバーを裏で起こし、専用のウィンドウで画面を開く。
// ウィンドウを閉じたら、自分が起こしたサーバー（と Mortal）を止めて終わる。
//
// 作り方: scripts\build_exe.ps1（Windows に入っている .NET Framework の csc.exe でビルドする）
// 置き場所: この exe は、mjcoach のフォルダと Python がある所に置いて使う。Python は次の順で探す。
//   1. runtime\pythonw.exe      … 配布用の一式（同梱の Python。scripts\build_dist.py が作る）
//   2. .venv\Scripts\pythonw.exe … 開発用のフォルダ
// 環境変数（ふつうは要らない）:
//   MJCOACH_PORT      … ポート番号（既定 8765）
//   MJCOACH_EDGE_ARGS … Edge に足す引数（確認用。例: --headless=new）
// 文法は C# 5 まで（csc.exe が古いので、文字列の $"" や ?. は使わない）。
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Management;
using System.Net;
using System.Net.Sockets;
using System.Threading;
using System.Windows.Forms;

static class Program
{
    const string Title = "麻雀コーチ";
    const int StartTimeoutSec = 180;   // 初めての起動は、ウイルス対策の検査などで時間がかかることがある
    static int Port = 8765;

    static string Url { get { return "http://127.0.0.1:" + Port + "/"; } }

    [STAThread]
    static int Main()
    {
        string root = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
        string tmp = Path.Combine(root, @"_cache\tmp");
        string logDir = Path.Combine(root, "logs");
        string profile = Path.Combine(root, @"_cache\app-window");
        Process server = null;
        Splash splash = null;
        try
        {
            int port;
            if (int.TryParse(Environment.GetEnvironmentVariable("MJCOACH_PORT"), out port) && port > 0 && port < 65536) Port = port;

            string py = FindPython(root);
            if (py == null || !Directory.Exists(Path.Combine(root, "mjcoach")))
            {
                Error("この exe は、一緒に入っているフォルダ（runtime・mjcoach など）と同じ場所に置いて使います。\n\n"
                    + "ZIP の中から直接開いた時は、先に「すべて展開」をして、展開したフォルダの中の exe を開いてください。\n\n今の場所: " + root);
                return 1;
            }
            try
            {
                Directory.CreateDirectory(tmp);
                Directory.CreateDirectory(logDir);
            }
            catch (Exception)
            {
                Error("このフォルダに書き込めません。ドキュメントやデスクトップなど、書き込める場所に置いてください。\n\n今の場所: " + root);
                return 1;
            }

            int state = Probe();
            if (state == 2) { Thread.Sleep(700); state = Probe(); }
            if (state == 2)
            {
                Error("ポート " + Port + " を別のソフトが使っているので、起動できません。\n\nそのソフトを終了してから、もう一度開いてください。");
                return 1;
            }
            if (state == 0)
            {
                splash = new Splash("麻雀コーチを起動しています…");
                splash.Show();
                Application.DoEvents();

                ProcessStartInfo psi = new ProcessStartInfo(py, "-X utf8 -u -m mjcoach.server");
                psi.WorkingDirectory = root;
                psi.UseShellExecute = false;
                psi.CreateNoWindow = true;
                psi.EnvironmentVariables["PYTHONUTF8"] = "1";
                psi.EnvironmentVariables["TEMP"] = tmp;
                psi.EnvironmentVariables["TMP"] = tmp;
                psi.EnvironmentVariables["MJCOACH_PORT"] = Port.ToString();
                psi.EnvironmentVariables["MJCOACH_LOG"] = Path.Combine(logDir, "server.log");
                server = Process.Start(psi);

                bool up = false;
                Stopwatch sw = Stopwatch.StartNew();
                while (sw.Elapsed.TotalSeconds < StartTimeoutSec)
                {
                    if (PortOpen() && Probe() == 1) { up = true; break; }
                    if (server.HasExited) break;
                    Pump(250);
                }
                if (!up)
                {
                    splash.Close();
                    splash = null;
                    KillTree(server);
                    Error("サーバーを起動できませんでした。\n\n記録: " + Path.Combine(logDir, "server.log"));
                    return 1;
                }
            }

            // 専用のウィンドウ（Edge）を開き、画面がサーバーにつながるのを待つ。
            // 開いた Edge がすぐ消えることがまれにあるので、つながらなければもう 1 回だけ開き直す
            string edge = FindEdge();
            bool opened = false;
            if (edge != null)
            {
                string args = "--app=" + Url
                    + " --user-data-dir=\"" + profile + "\""
                    + " --no-first-run --no-default-browser-check --disable-background-mode"
                    + " --disable-sync --window-size=1600,980";
                string extra = Environment.GetEnvironmentVariable("MJCOACH_EDGE_ARGS");
                if (!string.IsNullOrEmpty(extra)) args += " " + extra;
                for (int attempt = 0; attempt < 2 && !opened; attempt++)
                {
                    ProcessStartInfo e = new ProcessStartInfo(edge, args);
                    e.UseShellExecute = false;
                    Process.Start(e);
                    for (int i = 0; i < 40 && !opened; i++)   // 最長 20 秒
                    {
                        Pump(500);
                        opened = Screens() >= 1;
                    }
                    // つながってはいないが Edge は動いている（遅いだけ）なら、そのまま閉じるのを待つ
                    if (!opened && EdgeRunning(profile)) opened = true;
                }
            }
            if (splash != null) { splash.Close(); splash = null; }
            if (!opened)
            {
                // Edge が無い・開けない時は、ふつうのブラウザで開く。小さな窓を出しておき、それを閉じたら終わる
                Process.Start(Url);
                if (server != null) Application.Run(new Keeper(Url));
                return 0;
            }

            // ウィンドウが閉じる（＝この置き場所を使う Edge が 1 つも無くなる）まで待つ
            int missing = 0;
            while (missing < 2)
            {
                Thread.Sleep(1000);
                missing = EdgeRunning(profile) ? 0 : missing + 1;
            }
            return 0;
        }
        catch (Exception ex)
        {
            Error("起動に失敗しました。\n\n" + ex.Message);
            return 1;
        }
        finally
        {
            if (splash != null) splash.Close();
            if (server != null) KillTree(server);
        }
    }

    static string FindPython(string root)
    {
        string[] candidates = new string[] { @"runtime\pythonw.exe", @".venv\Scripts\pythonw.exe" };
        foreach (string c in candidates)
        {
            string p = Path.Combine(root, c);
            if (File.Exists(p)) return p;
        }
        return null;
    }

    static bool PortOpen()
    {
        try
        {
            using (TcpClient c = new TcpClient())
            {
                IAsyncResult r = c.BeginConnect("127.0.0.1", Port, null, null);
                bool ok = r.AsyncWaitHandle.WaitOne(300) && c.Connected;
                if (ok) c.EndConnect(r);
                return ok;
            }
        }
        catch (Exception) { return false; }
    }

    // 札（起動中の表示）を固まらせずに待つ
    static void Pump(int ms)
    {
        for (int t = 0; t < ms; t += 50) { Application.DoEvents(); Thread.Sleep(50); }
    }

    // サーバーの /api/status の中身（{"phase":"idle","screens":1} の形）。読めなければ null
    static string Status()
    {
        try
        {
            HttpWebRequest req = (HttpWebRequest)WebRequest.Create(Url + "api/status");
            req.Timeout = 3000;
            req.Proxy = null;
            using (WebResponse res = req.GetResponse())
            using (StreamReader r = new StreamReader(res.GetResponseStream()))
            {
                return r.ReadToEnd();
            }
        }
        catch (Exception) { return null; }
    }

    // 0 = 何も動いていない、1 = 麻雀コーチのサーバーが動いている、2 = 別のソフトがこのポートを使っている
    static int Probe()
    {
        if (!PortOpen()) return 0;
        string s = Status();
        return (s != null && s.IndexOf("\"phase\"", StringComparison.Ordinal) >= 0) ? 1 : 2;
    }

    // サーバーにつながっている画面の数。分からなければ -1
    static int Screens()
    {
        string s = Status();
        if (s == null) return -1;
        int i = s.IndexOf("\"screens\":", StringComparison.Ordinal);
        if (i < 0) return -1;
        i += 10;
        int n = 0;
        bool any = false;
        while (i < s.Length && char.IsDigit(s[i])) { n = n * 10 + (s[i] - '0'); i++; any = true; }
        return any ? n : -1;
    }

    static string FindEdge()
    {
        string[] bases = new string[] {
            Environment.GetEnvironmentVariable("ProgramFiles(x86)"),
            Environment.GetEnvironmentVariable("ProgramFiles"),
            Environment.GetEnvironmentVariable("LOCALAPPDATA"),
        };
        foreach (string b in bases)
        {
            if (string.IsNullOrEmpty(b)) continue;
            string p = Path.Combine(b, @"Microsoft\Edge\Application\msedge.exe");
            if (File.Exists(p)) return p;
        }
        return null;
    }

    // この置き場所（--user-data-dir）で動いている Edge があるか
    static bool EdgeRunning(string profile)
    {
        try
        {
            using (ManagementObjectSearcher s = new ManagementObjectSearcher(
                "SELECT CommandLine FROM Win32_Process WHERE Name = 'msedge.exe'"))
            {
                foreach (ManagementObject o in s.Get())
                {
                    string cl = o["CommandLine"] as string;
                    if (cl != null && cl.IndexOf(profile, StringComparison.OrdinalIgnoreCase) >= 0) return true;
                }
            }
        }
        catch (Exception) { return true; }   // 調べられない時は、閉じていないものとして待つ
        return false;
    }

    static void KillTree(Process p)
    {
        try
        {
            if (p.HasExited) return;
            ProcessStartInfo k = new ProcessStartInfo("taskkill", "/PID " + p.Id + " /T /F");
            k.UseShellExecute = false;
            k.CreateNoWindow = true;
            using (Process t = Process.Start(k)) { t.WaitForExit(8000); }
        }
        catch (Exception) { }
    }

    static void Error(string text)
    {
        MessageBox.Show(text, Title, MessageBoxButtons.OK, MessageBoxIcon.Warning);
    }
}

// 起動を待つ間に出す小さな札（前の窓の操作を奪わない）
sealed class Splash : Form
{
    public Splash(string text)
    {
        FormBorderStyle = FormBorderStyle.None;
        StartPosition = FormStartPosition.CenterScreen;
        ShowInTaskbar = false;
        Size = new Size(440, 110);
        BackColor = Color.FromArgb(22, 58, 46);
        Label l = new Label();
        l.Text = text;
        l.Dock = DockStyle.Fill;
        l.TextAlign = ContentAlignment.MiddleCenter;
        l.ForeColor = Color.FromArgb(240, 232, 210);
        l.Font = new Font("Yu Gothic UI", 13f);
        Controls.Add(l);
    }

    protected override bool ShowWithoutActivation { get { return true; } }

    protected override CreateParams CreateParams
    {
        get
        {
            CreateParams cp = base.CreateParams;
            cp.ExStyle |= 0x00000008 | 0x08000000;   // いちばん手前に出す | 操作を奪わない
            return cp;
        }
    }
}

// Edge が無いパソコン用: ふつうのブラウザで開いた時に出しておく窓。閉じると麻雀コーチが終わる
sealed class Keeper : Form
{
    public Keeper(string url)
    {
        Text = "麻雀コーチ";
        FormBorderStyle = FormBorderStyle.FixedSingle;
        MaximizeBox = false;
        StartPosition = FormStartPosition.CenterScreen;
        ClientSize = new Size(460, 150);
        Font = new Font("Yu Gothic UI", 10f);

        Label l = new Label();
        l.Text = "麻雀コーチは動いています。\nブラウザで " + url + " を開いて使います。\n\nこの窓を閉じると、麻雀コーチが終わります。";
        l.SetBounds(16, 12, 428, 84);
        Controls.Add(l);

        Button b = new Button();
        b.Text = "終了する";
        b.SetBounds(340, 104, 104, 32);
        b.Click += delegate { Close(); };
        Controls.Add(b);
    }
}
