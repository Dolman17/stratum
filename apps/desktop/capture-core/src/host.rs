use crate::{Error, Result};
use url::{Host, Url};

/// Accept only an HTTPS address on the person's own Tailscale network. `allow_local` is for development builds.
pub fn check(text: &str, allow_local: bool) -> Result<String> {
    let url = Url::parse(text.trim()).map_err(|_| Error::invalid("Enter the full address, such as https://stratum.your-tailnet.ts.net"))?;
    if !url.username().is_empty() || url.password().is_some() || url.query().is_some() || url.fragment().is_some() || !matches!(url.path(), "" | "/") {
        return Err(Error::invalid("Enter only the server address, with nothing after the name"));
    }
    let local = match url.host() {
        Some(Host::Domain(d)) => d == "localhost",
        Some(Host::Ipv4(ip)) => ip.is_loopback(),
        _ => false,
    };
    if !(allow_local && local && url.scheme() == "http") {
        if url.scheme() != "https" {
            return Err(Error::invalid("The address must start with https://"));
        }
        let tailnet = matches!(url.host(), Some(Host::Domain(d)) if d.strip_suffix(".ts.net").is_some_and(|name| name.contains('.')));
        if !tailnet {
            return Err(Error::invalid("The address must be your server's Tailscale name, which ends in .ts.net"));
        }
    }
    Ok(url.origin().ascii_serialization())
}

#[cfg(test)]
mod tests {
    use super::check;

    #[test]
    fn accepts_only_https_tailscale_names() {
        assert_eq!(check(" https://Stratum.tail1234.ts.net/ ", false).unwrap(), "https://stratum.tail1234.ts.net");
        assert_eq!(check("https://stratum.tail1234.ts.net:8443", false).unwrap(), "https://stratum.tail1234.ts.net:8443");
        for bad in [
            "http://stratum.tail1234.ts.net",
            "https://example.com",
            "https://ts.net",
            "https://evil.example/.ts.net",
            "https://a.ts.net.evil.example",
            "https://user:pw@stratum.tail1234.ts.net",
            "https://stratum.tail1234.ts.net/path",
            "https://100.64.0.1",
            "file:///c:/x",
            "stratum",
            "https://x.ts.net",
            "http://localhost:8000",
        ] {
            assert!(check(bad, false).is_err(), "{bad}");
        }
        assert_eq!(check("http://localhost:8000", true).unwrap(), "http://localhost:8000");
        assert!(check("http://example.com", true).is_err());
    }
}
