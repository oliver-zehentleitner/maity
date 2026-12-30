### Fixed

- web: the address-confirmation page and banner say the limit that refused the call
  (tsk-addz736m62ns). Too many confirm attempts, at most 10 a minute from one network, now read
  "Too many tries from your network just now", with the wait in minutes. Before, they read that
  the mail can be sent at most 3 times a day, which is the limit on sending it again only. The
  deletion of such an account, when refused for its rate, shows the hub's own words.
