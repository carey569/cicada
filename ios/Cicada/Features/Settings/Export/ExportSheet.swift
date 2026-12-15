import CicadaAdapters
import CicadaApplication
import CicadaDomain
import SwiftUI

/// 导出全部数据（从「我」→ 数据 打开）：输入密码，下载 zip，存到「文件」或分享。
///
/// 模型由「我」页持有：关掉这一页时（`onDismiss`）取消没下完的导出、删掉文件。
struct ExportSheet: View {
    @Bindable var model: ExportModel
    @Environment(\.dismiss) private var dismiss
    @FocusState private var passwordFocused: Bool
    @State private var movingToFiles = false
    @State private var message: String?

    var body: some View {
        NavigationStack {
            Form {
                switch model.phase {
                case .idle:
                    passwordSection
                case .exporting(let progress):
                    progressSection(progress)
                case .finished(let archive):
                    finishedSections(archive)
                }
            }
            .navigationTitle("导出全部数据")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(isFinished ? "完成" : "关闭") {
                        model.cancel()
                        dismiss()
                    }
                }
            }
            .interactiveDismissDisabled(model.isExporting)
            .fileMover(isPresented: $movingToFiles, file: archiveURL) { result in
                switch result {
                case .success:
                    model.didSaveToFiles()
                case .failure(let error):
                    if (error as? CocoaError)?.code != .userCancelled {
                        message = "没存进「文件」，可以试试「分享」→「存储到“文件”」"
                    }
                }
            }
            .errorAlert($message)
            .onAppear { passwordFocused = true }
        }
    }

    private var isFinished: Bool {
        if case .finished = model.phase { return true }
        return false
    }

    private var archiveURL: URL? {
        if case .finished(let archive) = model.phase { return archive.url }
        return nil
    }

    // MARK: - 输入密码

    @ViewBuilder
    private var passwordSection: some View {
        Section {
            SecureField("密码", text: $model.password)
                .textContentType(.password)
                .submitLabel(.go)
                .focused($passwordFocused)
                .onSubmit { model.start() }
            if let error = model.error {
                Text(error)
                    .foregroundStyle(.red)
            } else if model.wasCancelled {
                Text("已取消导出")
                    .foregroundStyle(.secondary)
            }
        } footer: {
            Text("导出包含你的全部记录、对话和提醒，以及上传过的原文件，打成一个 zip 压缩包。为了安全，请再输入一次密码。")
        }
        Section {
            Button("开始导出") { model.start() }
                .disabled(!model.canStart)
        }
    }

    // MARK: - 下载中

    private func progressSection(_ progress: ExportProgress?) -> some View {
        Section {
            VStack(alignment: .leading, spacing: 8) {
                if let fraction = progress?.fraction {
                    ProgressView(value: fraction)
                }
                HStack(spacing: 10) {
                    if progress?.fraction == nil {
                        ProgressView()
                    }
                    Text(progress.map { "正在下载：\($0.text)" } ?? "服务器正在打包…")
                        .monospacedDigit()
                }
            }
            .accessibilityElement(children: .combine)
            Button("取消", role: .destructive) { model.cancel() }
        } footer: {
            Text("数据多时服务器要先打包一会儿才开始下载。下载时可以切到别的 App，但时间长了系统会停掉下载。")
        }
    }

    // MARK: - 下载好了

    @ViewBuilder
    private func finishedSections(_ archive: ExportedArchive) -> some View {
        Section {
            LabeledContent("文件", value: archive.fileName)
            LabeledContent("大小", value: ByteCountText.format(archive.byteCount))
        } header: {
            Text("导出完成")
        } footer: {
            Text("压缩包里是 Markdown、JSON 和原文件。")
        }
        Section {
            if model.savedToFiles {
                Label("已存到「文件」", systemImage: "checkmark.circle.fill")
                    .foregroundStyle(.green)
            } else {
                Button {
                    movingToFiles = true
                } label: {
                    Label("存到「文件」", systemImage: "folder")
                }
                ShareLink(item: archive.url) {
                    Label("分享…", systemImage: "square.and.arrow.up")
                }
            }
        }
    }
}
