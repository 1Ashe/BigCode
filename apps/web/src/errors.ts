export function friendlyError(raw: string) {
  if (
    /self[- ]signed certificate|certificate in certificate chain|unable to verify|UNABLE_TO_VERIFY_LEAF_SIGNATURE|SELF_SIGNED_CERT_IN_CHAIN|certificate has expired/i.test(
      raw,
    )
  )
    return "无法安全连接到模型服务：当前系统不信任服务器的 HTTPS 证书。请检查代理设置，或将根证书安装到系统信任存储后重试。";
  if (/Missing environment variable/i.test(raw))
    return "缺少模型 API Key。请打开左下角「模型与设置」，补充密钥后重试。";
  if (
    /ECONNREFUSED|ENOTFOUND|fetch failed|connect ETIMEDOUT|socket disconnected|UND_ERR_CONNECT_TIMEOUT/i.test(
      raw,
    )
  )
    return "连接模型服务失败，请检查 Base URL、网络或代理设置后重试。";
  if (/HTTP 401|invalid api key|unauthorized|authentication/i.test(raw))
    return "模型服务拒绝了凭据，请打开「模型与设置」检查 API Key。";
  return raw;
}
