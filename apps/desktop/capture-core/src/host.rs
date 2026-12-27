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

/// Only a provider's own sign-in page may be opened in the person's browser.
pub fn sign_in_page(address: &str) -> bool {
    const PAGES: [&str; 3] = ["accounts.google.com", "www.dropbox.com", "login.microsoftonline.com"];
    url::Url::parse(address).is_ok_and(|u| u.scheme() == "https" && u.username().is_empty() && u.port().is_none() && u.host_str().is_some_and(|h| PAGES.contains(&h)))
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

    #[test]
    fn only_the_providers_sign_in_pages_are_opened() {
        for good in [
            "https://accounts.google.com/o/oauth2/v2/auth?x=1",
            "https://www.dropbox.com/oauth2/authorize",
            "https://login.microsoftonline.com/organizations/oauth2/v2.0/authorize",
        ] {
            assert!(super::sign_in_page(good), "{good}");
        }
        for bad in [
            "http://accounts.google.com/",
            "https://accounts.google.com.evil.example/",
            "https://x@accounts.google.com/",
            "https://accounts.google.com:8443/",
            "file:///C:/Windows/system32/calc.exe",
            "calc.exe",
            "",
        ] {
            assert!(!super::sign_in_page(bad), "{bad}");
        }
    }
}
