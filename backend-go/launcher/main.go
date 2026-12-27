package main

import (
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"net"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"time"
)

const launcherVersion = "2.0.0"
const defaultPort = 8000

type installState struct {
	LowMemory    bool   `json:"low_memory"`
	Architecture string `json:"architecture"`
}

func fail(format string, args ...any) {
	fmt.Fprintf(os.Stderr, "衡账启动失败："+format+"\n", args...)
	os.Exit(1)
}

func fileExists(path string) bool {
	info, err := os.Stat(path)
	return err == nil && !info.IsDir()
}

func dirExists(path string) bool {
	info, err := os.Stat(path)
	return err == nil && info.IsDir()
}

// findRoot walks up from the executable directory so the launcher works both
// from the source tree (backend-go/bin) and from an installed package root.
func findRoot(explicit string) (string, error) {
	var candidates []string
	if strings.TrimSpace(explicit) != "" {
		candidates = append(candidates, explicit)
	}
	if exe, err := os.Executable(); err == nil {
		dir := filepath.Dir(exe)
		for i := 0; i < 5; i++ {
			candidates = append(candidates, dir)
			parent := filepath.Dir(dir)
			if parent == dir {
				break
			}
			dir = parent
		}
	}
	for _, candidate := range candidates {
		absolute, err := filepath.Abs(candidate)
		if err != nil {
			continue
		}
		if fileExists(filepath.Join(absolute, "backend-py", "app", "main.py")) {
			return absolute, nil
		}
	}
	return "", errors.New("找不到 backend-py/app；请在完整解压后的衡账目录中运行启动器")
}

func findPython(root string) (string, error) {
	arch := "win_amd64"
	if runtime.GOARCH == "arm64" {
		arch = "win_arm64"
	}
	runtimePython := filepath.Join(root, "runtime", arch, "python", "python.exe")
	if fileExists(runtimePython) {
		return runtimePython, nil
	}
	venvPython := filepath.Join(root, ".venv", "Scripts", "python.exe")
	if fileExists(venvPython) {
		return venvPython, nil
	}
	if python, err := exec.LookPath("python.exe"); err == nil {
		return python, nil
	}
	return "", errors.New("未找到内置 Python 或项目 .venv，请重新安装完整安装包")
}

func portAvailable(port int) bool {
	listener, err := net.Listen("tcp4", fmt.Sprintf("127.0.0.1:%d", port))
	if err != nil {
		return false
	}
	_ = listener.Close()
	return true
}

func choosePort(requested int) (int, error) {
	if requested > 0 {
		if requested > 65535 {
			return 0, errors.New("端口必须在 1-65535 之间")
		}
		if !portAvailable(requested) {
			return 0, fmt.Errorf("指定端口 %d 已被占用", requested)
		}
		return requested, nil
	}
	if portAvailable(defaultPort) {
		return defaultPort, nil
	}
	listener, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		return 0, errors.New("没有可用的本机回环端口")
	}
	defer listener.Close()
	return listener.Addr().(*net.TCPAddr).Port, nil
}

func readInstallState(root string) installState {
	var state installState
	data, err := os.ReadFile(filepath.Join(root, "install.json"))
	if err != nil {
		return state
	}
	_ = json.Unmarshal(data, &state)
	return state
}

func setEnv(env []string, key, value string) []string {
	prefix := key + "="
	for index, item := range env {
		if strings.HasPrefix(strings.ToUpper(item), strings.ToUpper(prefix)) {
			env[index] = prefix + value
			return env
		}
	}
	return append(env, prefix+value)
}

func openBrowser(url string) {
	// Delay slightly so the Python service can bind its loopback port first.
	time.Sleep(1400 * time.Millisecond)
	var command *exec.Cmd
	if runtime.GOOS == "windows" {
		command = exec.Command("rundll32", "url.dll,FileProtocolHandler", url)
	} else {
		command = exec.Command("xdg-open", url)
	}
	_ = command.Start()
}

func main() {
	var rootFlag string
	var portFlag int
	var noBrowser bool
	var lowMemory bool
	flag.StringVar(&rootFlag, "root", "", "项目根目录（默认从启动器位置自动查找）")
	flag.IntVar(&portFlag, "port", 0, "本机监听端口（默认 8000，占用时自动选择空闲端口）")
	flag.BoolVar(&noBrowser, "no-browser", false, "不自动打开默认浏览器")
	flag.BoolVar(&lowMemory, "low-memory", false, "强制启用低内存模式")
	flag.Parse()

	root, err := findRoot(rootFlag)
	if err != nil {
		fail("%v", err)
	}
	python, err := findPython(root)
	if err != nil {
		fail("%v", err)
	}
	port, err := choosePort(portFlag)
	if err != nil {
		fail("%v", err)
	}
	state := readInstallState(root)
	isLowMemory := lowMemory || state.LowMemory
	mode := "标准模式（单进程）"
	if isLowMemory {
		mode = "低内存模式（单进程、低并发）"
	}
	url := fmt.Sprintf("http://127.0.0.1:%d/", port)
	env := os.Environ()
	env = setEnv(env, "ACCOUNTING_HOST", "127.0.0.1")
	env = setEnv(env, "ACCOUNTING_PORT", fmt.Sprintf("%d", port))
	if isLowMemory {
		env = setEnv(env, "ACCOUNTING_LOW_MEMORY", "1")
	} else {
		env = setEnv(env, "ACCOUNTING_LOW_MEMORY", "0")
	}
	env = setEnv(env, "ACCOUNTING_FRONTEND_DIR", filepath.Join(root, "frontend", "dist"))
	env = setEnv(env, "PYTHONUTF8", "1")
	env = setEnv(env, "PYTHONIOENCODING", "utf-8")
	env = setEnv(env, "PYTHONDONTWRITEBYTECODE", "1")

	fmt.Printf("衡账 · 本地小微记账（Go 启动器 v%s）\n", launcherVersion)
	fmt.Printf("访问地址：%s\n", url)
	fmt.Printf("运行环境：%s\n", python)
	fmt.Printf("运行配置：%s\n", mode)
	fmt.Println("本服务只监听 127.0.0.1；关闭本窗口或按 Ctrl+C 即可退出。")
	fmt.Println()

	if !noBrowser {
		go openBrowser(url)
	}
	command := exec.Command(python, "-m", "app")
	command.Dir = filepath.Join(root, "backend-py")
	command.Env = env
	command.Stdin = os.Stdin
	command.Stdout = os.Stdout
	command.Stderr = os.Stderr
	if err := command.Run(); err != nil {
		var exitError *exec.ExitError
		if errors.As(err, &exitError) {
			os.Exit(exitError.ExitCode())
		}
		fail("无法启动本机记账服务：%v", err)
	}
}
